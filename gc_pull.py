#!/usr/bin/env python3
"""
gc_pull.py — pull the facts straight off geocaching.com cache pages into a Geocache Field Guide save file.

It copies what the page shows and nothing more: no question interpretation, photo/policy guessing, or stage maths.
Every output includes a model_processing_guide and schema so the save can be handed directly to a model for
interpretation without carrying a separate prompt or enrichment script.

    python3 gc_pull.py GC9HK4D GC62H9E https://coord.info/GC1ABCD     # codes or links
    python3 gc_pull.py --file codes.txt                               # one code or link per line (# comments ok)
    python3 gc_pull.py --search --origin 38.8895,-77.0353 --radius 1.4 --types virtual earthcache multi
    ... add:  --out cache-report/field-save.json   --split cache-report/single   --trip "National Mall" --emoji 🏛️
              --visible   --include-found   --include-premium   --dump-html cache-report/raw

On first use, or with --signin, it opens a visible browser so you can sign in and then saves
geocaching_state.json locally. No separate sign-in script is required.
"""
import argparse
import asyncio
import base64
import json
import random
import re
import sys
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright

STATE_FILE = "geocaching_state.json"
TYPE_IDS = {2: "Traditional", 3: "Multi", 4: "Virtual", 8: "Puzzle", 137: "EarthCache"}
TYPE_WORDS = {"virtual": "virtual", "earthcache": "earth", "earth": "earth", "multi": "multi", "mystery": "mystery|unknown|puzzle",
              "puzzle": "mystery|unknown|puzzle", "traditional": "traditional", "trad": "traditional", "letterbox": "letterbox",
              "wherigo": "wherigo", "event": "event", "webcam": "webcam"}

SAVE_SCHEMA = {'questions': ['id', 'n', 'title', 'prompt', 'location', 'context', 'instructions', 'type', 'options', 'answerFields', 'unit', 'send'], 'questionTypes': ['text', 'textarea', 'number', 'choice', 'confirmation', 'image'], 'stages': ['id', 'title', 'note', 'desc', 'no_location', 'inputs', 'questions', 'choices', 'N', 'S', 'W', 'E', 'coords', 'offset', 'checks', 'manual_coords', 'finalDetails', 'checker'], 'stageInputs': ['id', 'l', 'L', 'kind', 'num', 'date', 'ph', 'ops', 'transform'], 'waypoints': ['id', 'prefix', 'name', 'type', 'code', 'coords', 'lat', 'lon', 'note', 'stage'], 'progress': ['ans', 'notes', 'st', 'solved', 'use_saved_final'], 'stageProgress': ['in', 'done', 'base', 'original', 'solved'], 'cacheExtras': ['personal_note', 'links', 'images', 'hint', 'checker']}

MODEL_PROCESSING_GUIDE = {
    "purpose": "Turn scraped facts into a complete, field-ready Geocache Field Guide save while preserving all caches, lists, progress, answers, personal notes, images and settings.",
    "rules": [
        "Preserve full descriptions and source facts. Never invent missing cache details or coordinates.",
        "Use ONE unified stages system for all progressive steps and questions. Leave top-level questions empty ([]). Put owner-verification, EarthCache, Virtual and required-photo questions inside stage.questions on the stage where they are answered.",
        "Never duplicate an item across stages or between inputs and questions: values that feed coordinate formulas or puzzle steps go in stage.inputs; answers sent to the cache owner go in stage.questions. Never put the same item in both.",
        "A stage may have no location (set no_location: true when a stage is answered anywhere or has no coordinates) and may hold multiple questions (e.g. an EarthCache with several stops and 2-3 questions per stop). All stage.questions compile in order for Copy answers / Send to owner.",
        "Create stable question ids and complete prompts with the location, object, action, subparts, examples, units and ambiguity-resolving details so the full description is rarely needed. Use type image for required photo tasks (exported as: Photo will be attached to log!).",
        "Convert each Multi or Puzzle step into an interactive stage. Use descriptive input labels rather than Value of A, preserve formulas exactly, and mark the last calculated coordinates as the final location.",
        "When a listing instructs math or text operations on an observed value before using it in a formula, attach ops to the input (e.g. \"ops\": [\"×2\", \"+3\"]). Supported ops: +N, -N, ×N, ÷N, digit sum, last N, letters, alphabet, count <char>. The app shows the step-by-step calculation under the field and uses the calculated result in later stages and formulas.",
        "Put each variable input on the stage where the observation is made. Earlier-stage variables are automatically available to later formulas; do not duplicate every input on the final stage.",
        "Associate waypoints with stable stage ids using waypoint.stage. Keep notes and unknown waypoint fields even if coordinates are unavailable; preserve raw observations, ops/transformations, offset bases, checker results and stage progress.",
        "Put final-container or hide information in finalDetails and attach checker links to the applicable stage.",
        "For Adventure Lab bonus/final caches that collect letter values from the Adventure Lab journal to compute final coordinates, use a SINGLE stage (with no_location: true) containing one input per letter, the final N/W formula, finalDetails, and checker links\u2014do not add a redundant empty second stage.",
        "Keep premium notes in personal_note and retain unknown fields rather than discarding them.",
        "Return valid geocache-field-save version 3 JSON and retain schema and model_processing_guide."
    ],
    "stage_input_examples": [
        {
            "l": "Look behind the sculpture and count the arrows pointing from the red dot to get A.",
            "L": "A",
            "num": True
        },
        {
            "l": "Count the steps, multiply by 2, then add 3 to get B.",
            "L": "B",
            "num": True,
            "ops": [
                "×2",
                "+3"
            ]
        },
        {
            "l": "Read the four-digit year on the plaque; its digits fill A through D.",
            "L": "ABCD"
        },
        {
            "l": "Record the words shown beneath the image for the checker.",
            "L": "",
            "kind": "text"
        }
    ]
}


def expired(url):
    return "/account/signin" in url or "/login" in url


def die_expired():
    sys.exit("Session expired — run this same script with --signin to refresh geocaching_state.json.")


async def ensure_login_state(playwright, state_path, force=False):
    """Create or refresh the reusable browser login without requiring a fourth helper script."""
    path = Path(state_path)
    if path.exists() and not force:
        return False
    browser = await playwright.chromium.launch(headless=False)
    context = await browser.new_context()
    page = await context.new_page()
    try:
        await page.goto("https://www.geocaching.com/account/signin", wait_until="domcontentloaded")
        print("\nSign in to geocaching.com in the browser window.")
        print("Complete any verification there, then return here and press Enter.")
        await asyncio.to_thread(input)
        if expired(page.url):
            print("The browser still appears to be on the sign-in page. Finish signing in, then press Enter again.")
            await asyncio.to_thread(input)
        if expired(page.url):
            raise RuntimeError("Sign-in was not completed; login state was not saved.")
        path.parent.mkdir(parents=True, exist_ok=True)
        await context.storage_state(path=str(path))
        print(f"Saved login state to {path}")
        return True
    finally:
        await browser.close()


def parse_loc(text):
    m = re.search(r"([NS])\s*(\d{1,2})\D+?(\d+(?:\.\d+)?)\D*?\s*([EW])\s*(\d{1,3})\D+?(\d+(?:\.\d+)?)", text or "", re.I)
    if not m:
        return None, None
    if float(m.group(3)) >= 60 or float(m.group(6)) >= 60:
        return None, None
    lat = int(m.group(2)) + float(m.group(3)) / 60
    lon = int(m.group(5)) + float(m.group(6)) / 60
    if lat > 90 or lon > 180:
        return None, None
    return (-lat if m.group(1).upper() == "S" else lat), (-lon if m.group(4).upper() == "W" else lon)


def rot13_hint(text):
    """The page stores hints ROT13-encoded; text inside [square brackets] is not encoded."""
    out, depth = [], 0
    for ch in text:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        if depth == 0 and ch.isalpha() and ch.isascii():
            base = ord("A") if ch.isupper() else ord("a")
            ch = chr((ord(ch) - base + 13) % 26 + base)
        out.append(ch)
    return "".join(out)


def to_code(token):
    m = re.search(r"\bGC[0-9A-Z]{2,8}\b", token.upper())
    return m.group(0) if m else None


# ---------------------------------------------------------------- search page (list of codes)
ROWS_JS = r"""() => {
  const out = {};
  const codeOf = h => ((h || '').match(/GC[0-9A-Z]+/i) || [''])[0].toUpperCase();
  document.querySelectorAll('a[href*="/geocache/GC"]').forEach(a => {
    const code = codeOf(a.href);
    if (!code || out[code]) return;
    let row = a;
    while (row.parentElement) {
      const p = row.parentElement;
      const codes = new Set([...p.querySelectorAll('a[href*="/geocache/GC"]')].map(x => codeOf(x.href)));
      if (codes.size > 1) break;
      row = p;
    }
    out[code] = {code, name: a.innerText.trim(), text: row.innerText, html: row.outerHTML.slice(0, 4000)};
  });
  return out;
}"""
ADVANCE_JS = r"""() => {
  const l = [...document.querySelectorAll('a[href*="/geocache/GC"]')].pop();
  if (l) l.scrollIntoView({block: 'end'});
  window.scrollTo(0, document.body.scrollHeight);
}"""
NEXT_SEL = ('button:has-text("Next"), a:has-text("Next"), [aria-label*="next" i], '
            'button:has-text("Load more"), button:has-text("Show more")')


def classify_row(r):
    blob = (r["html"] + " " + r["text"]).lower()
    t = None
    m = re.search(r"(?:wpttypes|cache-?types?|types?)[/_-]+(?:sm/|pins/|map/)?(\d+)", blob)
    if m and int(m.group(1)) in TYPE_IDS:
        t = TYPE_IDS[int(m.group(1))]
    elif "earthcache" in blob or "earth cache" in blob:
        t = "EarthCache"
    elif "virtual" in blob:
        t = "Virtual"
    return {"code": r["code"], "type": t, "premium_only": "premium" in blob}


async def search(context, origin, radius):
    page = await context.new_page()
    await page.goto(f"https://www.geocaching.com/play/search?origin={origin[0]},{origin[1]}&radius={radius}mi", wait_until="domcontentloaded")
    if expired(page.url):
        die_expired()
    try:
        await page.wait_for_selector('a[href*="/geocache/GC"]', timeout=30000)
    except Exception:
        sys.exit("No cache links on the search page. Try --visible, or pass codes directly.")
    rows, stale = {}, 0
    for rnd in range(300):
        new = await page.evaluate(ROWS_JS)
        before = len(rows)
        for k, v in new.items():
            rows.setdefault(k, v)
        stale = 0 if len(rows) > before else stale + 1
        print(f"  search round {rnd + 1}: {len(rows)} caches")
        if stale >= 3:
            break
        nxt = page.locator(NEXT_SEL).first
        try:
            if await nxt.count() and await nxt.is_visible() and await nxt.is_enabled():
                await nxt.click()
            else:
                await page.evaluate(ADVANCE_JS)
        except Exception:
            await page.evaluate(ADVANCE_JS)
        await page.wait_for_timeout(1500)
    await page.close()
    return [classify_row(r) for r in rows.values()]


# ---------------------------------------------------------------- one cache page
PAGE_JS = r"""() => {
  const T = s => { const e = document.querySelector(s); return e ? e.innerText.trim() : ''; };
  const latlon = document.querySelector('#uxLatLon');
  const stars = [...document.querySelectorAll('#ctl00_ContentBody_diffTerr img[alt*="out of"], #ctl00_ContentBody_diffTerr [title*="out of"]')].map(i => i.alt || i.title);
  const sizeEl = document.querySelector('#ctl00_ContentBody_size');
  const sizeImg = document.querySelector('.CacheSize img[alt^="Size"], #ctl00_ContentBody_size img');
  const descRoots = ['#ctl00_ContentBody_ShortDescription', '#ctl00_ContentBody_LongDescription'].map(s => document.querySelector(s)).filter(Boolean);
  const links = [], imgs = [], seen = new Set();
  descRoots.forEach(root => {
    root.querySelectorAll('a[href]').forEach(a => { const u = a.href; if (/^https?:/i.test(u) && !seen.has(u)) { seen.add(u); links.push({text: (a.innerText || '').trim().replace(/\s+/g, ' ') || u, url: u}); } });
    root.querySelectorAll('img[src]').forEach(i => { if (/^https?:/i.test(i.src) && !imgs.includes(i.src)) imgs.push(i.src); });
  });
  const attrs = [...document.querySelectorAll('img[src*="/attributes/"]')].filter(i => !/blank/.test(i.src)).map(i => ({name: (i.alt || '').trim(), no: /-no\./.test(i.src)}));
  const wps = [...document.querySelectorAll('#ctl00_ContentBody_Waypoints tbody tr')].map(r => ({
    cells: [...r.querySelectorAll('td')].map(td => td.innerText.replace(/\s+/g, ' ').trim()),
    types: [...r.querySelectorAll('img')].map(i => i.alt || i.title || '').filter(Boolean),
    text: r.innerText.replace(/\s+/g, ' ').trim(),
    links: [...r.querySelectorAll('a[href]')].map(a => a.href).filter(u => /^https?:/i.test(u))}));
  const msg = document.querySelector('a[href*="messagecenter"]');
  const personalNote = T('#ctl00_ContentBody_uxPersonalNote') || T('#ctl00_ContentBody_PersonalNote') || T('.personal-note') || T('[data-testid="personal-note"]');
  const integratedChecker = [...document.querySelectorAll('button, a, input[type="submit"], input[type="button"]')].some(e => /check (?:my )?solution|solution checker|check coordinates/i.test((e.innerText || e.value || e.getAttribute('aria-label') || '').trim()));
  const warn = [...document.querySelectorAll('.OldWarning, .Warning, #ctl00_ContentBody_archivedMessage, .NoPrint.Warning')].map(e => e.innerText.trim()).filter(Boolean).join(' | ');
  return {
    title: document.title, name: T('#ctl00_ContentBody_CacheName'), owner: T('#ctl00_ContentBody_mcd1 a') || T('#ctl00_ContentBody_mcd1'),
    placed: T('#ctl00_ContentBody_mcd2'), found: (document.querySelector('div.FoundStatus') || {innerText: ''}).innerText.includes('Found It!'),
    latlon: latlon ? latlon.innerText.trim() : '', corrected: latlon ? latlon.classList.contains('italic') : false,
    diff: stars[0] || '', terr: stars[1] || '', size: sizeImg ? (sizeImg.alt || '').replace(/^Size:\s*/i, '') : (sizeEl ? sizeEl.innerText.replace(/^Size:\s*/i, '').trim() : ''),
    short: T('#ctl00_ContentBody_ShortDescription'), long: T('#ctl00_ContentBody_LongDescription'), hint: T('#div_hint'),
    favs: T('#uxFavContainerLink') || T('.favorite-value'), personalNote, integratedChecker, attrs, links, imgs, wps, warn, messageUrl: msg ? msg.href : ''
  };
}"""


def num_from(alt):
    m = re.search(r"(\d+(?:\.\d+)?)\s*out of", alt or "")
    return float(m.group(1)) if m else None


def parse_waypoints(rows):
    """Waypoint table rows -> [{prefix, name, type, code, coords, note, lat, lon}].  A row starting 'Note:' belongs to the one above."""
    out = []
    for r in rows:
        text = r["text"]
        if not text:
            continue
        if re.match(r"^\s*Note\s*:", text, re.I) and out:
            out[-1]["note"] = re.sub(r"^\s*Note\s*:\s*", "", text, flags=re.I)
            continue
        cells = [c for c in r["cells"] if c]
        coord = next((c for c in cells if re.search(r"[NS]\s*\d", c) and re.search(r"[EW]\s*\d", c)), "")
        coord = coord or ("???" if any("?" in c for c in cells) else "")
        rest = [c for c in cells if c != coord]
        prefix = next((c for c in rest if re.fullmatch(r"[A-Z0-9]{1,4}", c)), "")
        code = next((c for c in rest if re.fullmatch(r"[A-Z0-9]{5,8}", c) and c != prefix), "")
        name = max((c for c in rest if c not in (prefix, code) and re.search(r"[A-Za-z]", c)), key=len, default="")
        lat, lon = parse_loc(coord)
        out.append({"prefix": prefix, "name": name, "type": (r["types"] or [""])[-1], "code": code,
                    "coords": "" if lat is None else coord, "note": "", "lat": lat, "lon": lon})
    return out


def checker_badge(url):
    expanded = url
    try:
        expanded += " " + bytes.fromhex(url.rsplit("/", 1)[-1]).decode()
    except (ValueError, UnicodeError):
        pass
    return bool(re.search(r"certitudes?\.(org|com)/logo|certitude.*(?:badge|logo)", expanded, re.I))


def build_record(code, d):
    m = re.search(r"\(([^)]+)\)", d["title"] or "")
    lat, lon = parse_loc(d["latlon"])
    desc = "\n\n".join(x for x in (d["short"], d["long"]) if x)
    checkers = []
    for link in d["links"]:
        if re.search(r"certitude|geocheck|checker", link["url"] + " " + link["text"], re.I):
            checkers.append({"label": "Certitude" if "certitude" in link["url"].lower() else "Coordinate checker", "url": link["url"]})
    if d.get("integratedChecker"):
        checkers.append({"label": "Geocaching.com checker", "url": f"https://coord.info/{code}", "integrated": True})
    rec = {
        "code": code, "name": d["name"] or code, "type": m.group(1) if m else "", "url": f"https://coord.info/{code}",
        "original_coords": "" if d["corrected"] else d["latlon"], "corrected_coords": d["latlon"] if d["corrected"] else "",
        "owner": d["owner"], "coords": d["latlon"], "lat": lat, "lon": lon,
        "d": num_from(d["diff"]), "t": num_from(d["terr"]), "size": d["size"],
        "description": desc, "hint": rot13_hint(d["hint"]) if d["hint"] else "", "personal_note": d.get("personalNote", ""),
        "links": d["links"], "checker": checkers, "images": [{"url": u, "name": f"Listing image {i + 1}"} for i, u in enumerate(d["imgs"]) if not checker_badge(u)],
        "waypoints": parse_waypoints(d["wps"]),
        "questions": [],                       # left empty on purpose — fill in with your own model
        "extra": {"placed": d["placed"], "attributes": [("NOT " if a["no"] else "") + a["name"] for a in d["attrs"] if a["name"]],
                  "favorites": d["favs"], "coords_corrected": d["corrected"], "page_notice": d["warn"],
                  "scraped": datetime.now().isoformat(timespec="seconds")},
    }
    missing = [k for k in ("name", "coords", "d", "t", "size", "owner") if not rec.get(k) and rec.get(k) != 0]
    return rec, missing, d["found"]


async def scrape(context, code, dump_dir):
    page = await context.new_page()
    try:
        await page.goto(f"https://coord.info/{code}", wait_until="domcontentloaded")
        if expired(page.url):
            die_expired()
        try:
            await page.wait_for_selector("#ctl00_ContentBody_CacheName", timeout=20000)
        except Exception:
            body = (await page.inner_text("body")).lower()
            if "premium member" in body:
                return None, "premium-only", False
            raise
        if dump_dir:
            Path(dump_dir).mkdir(parents=True, exist_ok=True)
            (Path(dump_dir) / f"{code}.html").write_text(await page.content(), encoding="utf-8")
        d = await page.evaluate(PAGE_JS)
    finally:
        await page.close()
    rec, missing, found = build_record(code, d)
    return rec, missing, found


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("codes", nargs="*", help="GC codes or cache links")
    ap.add_argument("--file", help="text file with one GC code or link per line")
    ap.add_argument("--search", action="store_true", help="collect codes from the geocaching.com search page")
    ap.add_argument("--origin", default="38.889484,-77.035279", help="lat,lon for --search")
    ap.add_argument("--radius", type=float, default=1.4, help="miles, for --search")
    ap.add_argument("--types", nargs="*", default=[], help="with --search: keep only these types (virtual earthcache multi mystery traditional ...)")
    ap.add_argument("--out", default="cache-report/field-save.json")
    ap.add_argument("--split", help="also write one single-cache file per GC code into this folder")
    ap.add_argument("--trip", help="group everything into a list with this title")
    ap.add_argument("--emoji", default="", help="emoji for that list")
    ap.add_argument("--visible", action="store_true")
    ap.add_argument("--signin", action="store_true", help="create or refresh the saved geocaching.com login, then optionally continue pulling caches")
    ap.add_argument("--include-found", action="store_true")
    ap.add_argument("--include-premium", action="store_true")
    ap.add_argument("--dump-html", metavar="DIR", help="save each page's raw HTML (for debugging selectors)")
    ap.add_argument("--state", default=STATE_FILE)
    a = ap.parse_args()

    codes = [to_code(t) for t in a.codes]
    if a.file:
        for line in Path(a.file).read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                codes.append(to_code(line))
    codes = [c for c in dict.fromkeys(codes) if c]
    async with async_playwright() as p:
        signed_in = await ensure_login_state(p, a.state, a.signin)
        if signed_in and not codes and not a.search:
            return
        browser = await p.chromium.launch(headless=not a.visible)
        context = await browser.new_context(storage_state=a.state)
        try:
            skipped = []
            if a.search:
                origin = tuple(float(x) for x in a.origin.split(","))
                print(f"Searching {a.radius} mi around {origin}…")
                want = [TYPE_WORDS[t.lower()] for t in a.types if t.lower() in TYPE_WORDS]
                for r in await search(context, origin, a.radius):
                    if r["premium_only"] and not a.include_premium:
                        skipped.append(r["code"] + " (premium-only)")
                    else:
                        codes.append(r["code"])
                codes = list(dict.fromkeys(codes))
            else:
                want = []
            if not codes:
                sys.exit("Nothing to pull: give GC codes/links, --file, or --search.")
            print(f"Pulling {len(codes)} cache page(s)…")
            recs = []
            for i, code in enumerate(codes, 1):
                try:
                    rec, info, found = await scrape(context, code, a.dump_html)
                except Exception as e:
                    print(f"[{i}/{len(codes)}] {code} FAILED: {e}")
                    skipped.append(f"{code} (error)")
                    continue
                if rec is None:
                    print(f"[{i}/{len(codes)}] {code} {info} — skipped")
                    skipped.append(f"{code} ({info})")
                    continue
                if found and not a.include_found:
                    print(f"[{i}/{len(codes)}] {code} already found — skipped")
                    continue
                if want and not any(re.search(w, rec["type"].lower()) for w in want):
                    print(f"[{i}/{len(codes)}] {code} is {rec['type']} — not in --types, skipped")
                    continue
                recs.append(rec)
                print(f"[{i}/{len(codes)}] {code} {rec['type']:<14} {len(rec['waypoints'])} waypoints  {rec['name']}" + (f"   (page had no: {', '.join(info)})" if info else ""))
                await asyncio.sleep(random.uniform(2, 4))
        finally:
            await browser.close()

    save = {"format": "geocache-field-save", "version": 3, "exported": datetime.now().isoformat(timespec="seconds"),
            "schema": SAVE_SCHEMA, "model_processing_guide": MODEL_PROCESSING_GUIDE,
            "settings": {"north": "true", "decl": -10.1, "mapProvider": "simple", "apiKeys": {"carto": ""}},
            "caches": recs, "trips": [], "prog": {}}
    if a.trip:
        save["trips"].append({"name": a.trip, "emoji": a.emoji, "codes": [r["code"] for r in recs]})
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(save, indent=2, ensure_ascii=False), encoding="utf-8")
    if a.split:
        Path(a.split).mkdir(parents=True, exist_ok=True)
        for r in recs:
            (Path(a.split) / f"{r['code']}.json").write_text(json.dumps({"format": "geocache-field-save", "version": 3,
                "schema": SAVE_SCHEMA, "model_processing_guide": MODEL_PROCESSING_GUIDE, "cache": r}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{len(recs)} caches -> {out}" + (f" (+ single files in {a.split})" if a.split else ""))
    if skipped:
        print("Skipped:", ", ".join(skipped))


if __name__ == "__main__":
    asyncio.run(main())

