"""Synthetic regressions for import, portable data, stage editing and media."""
import base64
import functools
import gzip
import json
import http.server
import os
import threading
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from test_plan_map import ROOT, QuietServer

FIXTURE = {
    "format": "geocache-field-save", "version": 2,
    "caches": [
        {
            "code": "GCAUDIT", "name": "Audit", "type": "Multi",
            "lat": 38.8, "lon": -77.1,
            "stages": [
                {"id": "s1", "title": "First", "desc": "Original first description",
                 "inputs": [{"id": "inputA", "l": "Count", "L": "A", "num": True}],
                 "choices": [], "N": "38 48.00A", "W": "77 06.000",
                 "custom_stage_metadata": {"preserved": True}},
                {"id": "s2", "title": "Second", "inputs": [], "choices": []},
            ],
            "waypoints": [
                {"prefix": "01", "name": "Stop one", "stage": "s1",
                 "description": "Original waypoint description", "lat": 38.8, "lon": -77.1,
                 "custom_waypoint_metadata": {"preserved": True}},
                {"prefix": "02", "name": "Parking", "type": "Parking",
                 "lat": 38.81, "lon": -77.11},
            ],
            "images": [{"id": "audit-image", "name": "Test image"}],
        },
        {"code": "GCOTHER", "name": "Other", "type": "Traditional",
         "images": [{"id": "other-image", "name": "Other image"}]},
    ],
    "trips": [{"id": "audit-trip", "name": "Audit trip", "codes": ["GCAUDIT"]}],
    "prog": {"GCAUDIT": {"st": {"s1": {"in": {"0": "3"}, "done": False}}}},
    "recovery": {"GCAUDIT": [], "GCOTHER": []},
    "conflicts": [{"id": "a", "code": "GCAUDIT", "path": ["notes"], "local": "a", "incoming": "b"},
                  {"id": "b", "code": "GCOTHER", "path": ["notes"], "local": "c", "incoming": "d"}],
    "media_archive": [{"id": "audit-image"}, {"id": "other-image"}],
    "private_envelope_field": "Do not include in scoped export",
}



def check_image_backups(page):
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jLZkAAAAASUVORK5CYII="
    )
    host = "https://listing-images.example/"
    page.route(host + "**", lambda route: route.fulfill(
        body=png, content_type="image/png",
        headers={"Access-Control-Allow-Origin": "*" if "/allowed" in route.request.url else "https://other.example"},
    ))
    page.evaluate("""host => {
        C('GCAUDIT').images.push(
            {id:'downloadable',url:host+'allowed.png',name:'Downloadable'},
            {id:'second-download',url:host+'allowed-2.png',name:'Second downloadable'},
            {id:'blocked',url:host+'blocked.png',caption:'Keep this caption'},
            {id:'temporary-image',name:'Temporary image'}
        );
        DB.mediaArchive.push({id:'archive-download',url:host+'allowed-archive.png'});
        UI.tab='data';render();
    }""", host)
    assert page.evaluate("""url => new Promise(resolve => {
        const img = new Image();
        img.onload = () => resolve(true); img.onerror = () => resolve(false); img.src = url;
    })""", host + "blocked.png")
    page.get_by_role("button", name="Check offline images").click()
    expect(page.locator("#offline-status")).to_contain_text("1 saved on this device · 1 temporary · 5 missing")
    page.get_by_role("button", name="Try downloading linked images").click()
    expect(page.locator("#offline-status")).to_contain_text("4 newly saved · 5 saved on this device · 0 temporary · 2 missing")
    initial = page.evaluate("buildSaveFull('all', true)")
    assert initial["portability"]["included_count"] == 5
    assert {im["id"] for im in initial["portability"]["missing_images"]} == {"blocked", "other-image"}
    page.get_by_text("Images that need attention (2)").click()
    page.locator('[data-offline-file="blocked"]').set_input_files(
        {"name": "saved.png", "mimeType": "image/png", "buffer": png}
    )
    expect(page.locator("#offline-status")).to_contain_text("6 saved on this device · 0 temporary · 1 missing")
    page.locator("#sec-export > summary").click()
    with page.expect_download() as export:
        page.get_by_role("button", name="Download compressed full backup").click()
    backup = export.value.path().read_bytes()
    full = json.loads(gzip.decompress(backup))
    blocked = next(im for im in full["caches"][0]["images"] if im["id"] == "blocked")
    assert blocked["caption"] == "Keep this caption" and blocked["url"] == host + "blocked.png"
    assert base64.b64decode(blocked["data"].split(",")[1]) == png
    assert len(full["portability"]["missing_images"]) == 1
    assert page.evaluate("""async () => {
        const pack = await buildImagePack('all');
        return pack.images.some(im => im.id === 'archive-download') &&
            pack.images.some(im => im.id === 'temporary-image') && pack.missing.length === 1;
    }""")
    # Import several images in one operation with no network access to their hosts.
    encoded = "data:image/png;base64," + base64.b64encode(png).decode()
    pack = {
        "format": "geocache-field-images", "version": 1,
        "images": [{"id": id, "data": encoded} for id in ["other-image", "extra-image"]],
    }
    before = page.evaluate("JSON.stringify([DB.caches, DB.prog, DB.trips])")
    pack_file = {"name": "images.json.gz", "mimeType": "application/gzip",
                 "buffer": gzip.compress(json.dumps(pack).encode())}
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Import image pack").click()
    chooser.value.set_files(pack_file)
    expect(page.locator("#offline-import-status")).to_contain_text("2 stored")
    expect(page.locator("#offline-status")).to_contain_text("8 saved on this device · 0 temporary · 0 missing")
    assert page.evaluate("JSON.stringify([DB.caches, DB.prog, DB.trips])") == before
    page.locator("#offline-pack").set_input_files(pack_file)
    expect(page.locator("#offline-import-status")).to_contain_text("2 already available")
    # Confirm the bytes survive a reload and a full import into fresh browser storage.
    page.reload()
    assert page.evaluate("async () => Boolean(await imgGetStored('blocked'))")
    restored = page.context.browser.new_context()
    try:
        copy = restored.new_page()
        copy.route("**/*", lambda route: route.continue_() if route.request.url.startswith(page.url) else route.abort())
        copy.goto(page.url)
        assert copy.evaluate("""async backup => {
            const imported = await importSave(JSON.stringify(backup), {mode:'replace',dest:'file'});
            return imported.ok && Boolean(await imgGetStored('blocked')) &&
                Boolean(await imgGetStored('archive-download'));
        }""", full)
    finally:
        restored.close()

def check_review_regressions(page):
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jLZkAAAAASUVORK5CYII="
    )
    png_b64 = "data:image/png;base64," + base64.b64encode(png).decode()
    png2_b64 = "data:image/png;base64," + base64.b64encode(png + b"\x00").decode()

    # 1. Partial mergeRecord preserves existing stage & question fields instead of blanking them.
    assert page.evaluate("""async () => {
        const beforeS1 = C('GCAUDIT').stages.find(s => s.id === 's1');
        beforeS1.note = 'Keep stage note';
        beforeS1.finalDetails = 'Behind stone wall';
        C('GCAUDIT').questions = [{id:'q1', prompt:'Full prompt', title:'Short title', location:'By gate', type:'text', options:[], answerFields:[]}];
        const res = await importSave(JSON.stringify({
            code:'GCAUDIT',
            stages:[{id:'s1', title:'First renamed'}],
            questions:[{id:'q1', prompt:'Full prompt updated'}]
        }), {mode:'merge', dest:'file'});
        const s1 = C('GCAUDIT').stages.find(s => s.id === 's1');
        const q1 = findQuestion('GCAUDIT', 'q1')?.q;
        return res.ok && s1.title === 'First renamed' && s1.note === 'Keep stage note' &&
            s1.desc === 'Original first description' && s1.finalDetails === 'Behind stone wall' &&
            s1.inputs.length === 1 && q1.title === 'Short title' && q1.location === 'By gate';
    }""")

    # 2. textToStages allows explicitly removing finalDetails and checker lines.
    assert page.evaluate("""() => {
        const s = C('GCAUDIT').stages.find(s => s.id === 's1');
        s.checker = [{label:'Certitude', url:'https://www.certitudes.org/certitude'}];
        const edited = stagesToText(C('GCAUDIT').stages).split('\\n').filter(l => !/^(final|checker):/i.test(l)).join('\\n');
        const next = textToStages(edited, C('GCAUDIT').stages).find(x => x.id === 's1');
        return next.finalDetails === '' && next.checker.length === 0;
    }""")

    # 3. importSave tolerates null items in caches arrays, ignores prototype keys in prog,
    #    and migrates/wraps newly imported pre-v2 GC6Z05A saves cleanly.
    assert page.evaluate("""async () => {
        const payload = {
            format: 'geocache-field-save', version: 2,
            caches: [
                null,
                {
                    code: 'GC6Z05A', name: 'Basilica', type: 'Multi',
                    stages: [
                        {id:'s1', title:'Stage 1', inputs:[]},
                        {id:'s2', title:'Stage 2', inputs:[]},
                        {id:'s3', title:'Final', inputs:[
                            {id:'A', l:'A', L:'A', num:true},
                            {id:'B', l:'B', L:'B', num:true},
                            {id:'C', l:'C', L:'C', num:true},
                            {id:'D', l:'D', L:'D', num:true}
                        ], N:'38 55.AB0', W:'77 00.CD0'}
                    ]
                }
            ],
            prog: {
                toString: {logged: true},
                GC6Z05A: {st: {s3: {in: {'0':'4', '1':'10', '2':'8', '3':'2'}, done: false}}}
            }
        };
        const res = await importSave(JSON.stringify(payload), {mode:'merge', dest:'file'});
        const st = DB.prog.GC6Z05A?.st || {};
        return res.ok && !Object.hasOwn(DB.prog, 'toString') && !C('toString') &&
            st.s1?.in?.[0] === '4' && st.s1?.in?.[1]?.legacy === '10' &&
            st.s2?.in?.[0]?.legacy === '8' && st.s2?.in?.[1]?.legacy === '2' &&
            !Object.keys(st.s3?.in || {}).some(k => /^\\d+$/.test(k));
    }""")

    # 4. importImagePack works even without crypto.subtle (non-secure origin fallback),
    #    and #offline-pack rejects prototype-pollution payloads.
    assert page.evaluate("""async ([d1, d2]) => {
        const origSubtle = crypto.subtle;
        Object.defineProperty(crypto, 'subtle', {value: undefined, configurable: true});
        try {
            const r1 = await importImagePack({format:'geocache-field-images', version:1, images:[{id:'nosubtle-img', data:d1}]});
            const r2 = await importImagePack({format:'geocache-field-images', version:1, images:[{id:'nosubtle-img', data:d1}]});
            const r3 = await importImagePack({format:'geocache-field-images', version:1, images:[{id:'nosubtle-img', data:d2}]});
            return r1.ok && r2.ok && /1 already available/.test(r2.msg) &&
                r3.ok && /1 differing/.test(r3.msg);
        } finally {
            Object.defineProperty(crypto, 'subtle', {value: origSubtle, configurable: true});
        }
    }""", [png_b64, png2_b64])
    page.evaluate("UI.tab='data';render()")
    page.locator("#offline-pack").set_input_files({
        "name": "bad.json", "mimeType": "application/json",
        "buffer": b'{"format":"geocache-field-images","version":1,"__proto__":{},"images":[]}'
    })
    expect(page.locator("#offline-import-status")).to_contain_text("Unsafe object property")

    # 5. Deleting a cache cleans up its conflicts, recovery records, and unreferenced IndexedDB blobs.
    assert page.evaluate("""async dataUrl => {
        const blob = dataURLToBlob(dataUrl);
        await imgPut('delete-me-blob', blob);
        DB.caches.GCDEL = {code:'GCDEL', name:'To delete', type:'Traditional', images:[{id:'delete-me-blob', name:'x'}]};
        DB.recovery = DB.recovery || {};
        DB.recovery.GCDEL = [{saved:'2026-01-01', record:{code:'GCDEL', images:[{id:'delete-me-blob'}]}}];
        DB.conflicts = (DB.conflicts || []).concat([{id:'c-del', code:'GCDEL', path:['notes'], local:'a', incoming:'b', resolved:false}]);
        deleteSavedCache('GCDEL');
        await new Promise(r => setTimeout(r, 50));
        return !C('GCDEL') && !DB.recovery.GCDEL &&
            !(DB.conflicts || []).some(c => c.code === 'GCDEL') &&
            !(await imgGetStored('delete-me-blob'));
    }""", png_b64)

    # 6. Clearing magnetic declination falls back to -10.1 after reload (not 0).
    page.evaluate("""() => {
        openCompass(38.8, -77.1, 'Test');
        const input = document.getElementById('decl');
        input.value = '';
        input.dispatchEvent(new Event('input', {bubbles:true}));
        flushSave();
    }""")
    page.reload()
    assert page.evaluate("DECL() === -10.1")

    # 7. NaN GPS heading does not corrupt NAV.course / compass rotation.
    assert page.evaluate("""() => {
        NAV.ringDisp = 0; NAV.heading = null;
        NAV.course = Number.isFinite(NaN) && 2 > 0.7 ? NaN : null;
        openCompass(38.8, -77.1, 'Test');
        NAV.pos = {latitude: 38.801, longitude: -77.101, accuracy: 5, heading: NaN, speed: 2};
        paintNav();
        const tf = document.getElementById('nring')?.getAttribute('transform') || '';
        closeModal();
        return !tf.includes('NaN');
    }""")

    # 8. nearestOrder and planRow respect saved final coordinates (cachePosition).
    assert page.evaluate("""() => {
        DB.caches.GCNOPOST = {code:'GCNOPOST', name:'Solved only', type:'Puzzle', lat:null, lon:null, stages:[], questions:[], images:[], waypoints:[], links:[], policy:[]};
        DB.caches.GCFAR = {code:'GCFAR', name:'Far', type:'Traditional', lat:39.5, lon:-77.5, stages:[], questions:[], images:[], waypoints:[], links:[], policy:[]};
        PR('GCNOPOST').solved = 'N 38° 48.100 W 077° 06.100';
        const trip = {id:'order-test', name:'Order', emoji:'', codes:['GCAUDIT', 'GCFAR', 'GCNOPOST']};
        DB.trips.push(trip);
        nearestOrder(trip);
        UI.tab = 'plan'; UI.planScope = {k:'trip', id:'order-test'}; renderPlan();
        const rowText = document.querySelector('[data-plan-code="GCNOPOST"]')?.textContent || '';
        return JSON.stringify(trip.codes) === JSON.stringify(['GCAUDIT', 'GCNOPOST', 'GCFAR']) &&
            !rowText.includes('no coordinates');
    }""")

    # 9. Southern hemisphere formula label, zero/empty started() handling, owner textarea autogrow, and Escape modal close.
    assert page.evaluate("""() => {
        DB.caches.GCSOUTH = {
            code:'GCSOUTH', name:'South', type:'Multi', lat:-33.8, lon:151.2,
            stages:[
                {id:'s1', title:'South stage', inputs:[{id:'A', l:'Value', L:'A', num:true}], S:'33 50.00A', E:'151 12.000', choices:[]},
                {id:'s2', title:'Verify', owner_answers:true, inputs:[{id:'v1', l:'Explain', kind:'text'}], choices:[]}
            ], questions:[], images:[], waypoints:[], links:[], policy:[]
        };
        PR('GCSOUTH').st = {s1:{in:{0:{value:''}}, done:false}};
        const emptyObjStarted = started('GCSOUTH');
        PR('GCSOUTH').st = {s1:{in:{0:0}, done:false}};
        const zeroStarted = started('GCSOUTH');
        PR('GCSOUTH').st = {s1:{in:{}, done:false}};
        UI.tab = 'field'; UI.fieldCache = 'GCSOUTH'; render();
        const southLabel = document.querySelector('#seq-GCSOUTH-s1 .lab')?.textContent;
        const ta = document.querySelector('#card-GCSOUTH .stageqs textarea');
        const h0 = ta.offsetHeight;
        ta.value = 'Line 1\\nLine 2\\nLine 3\\nLine 4\\nLine 5\\nLine 6';
        ta.dispatchEvent(new Event('input', {bubbles:true}));
        const grew = ta.offsetHeight > h0;
        detailsModal('GCSOUTH');
        const opened = !document.getElementById('modal').hidden && document.querySelector('.mbox')?.getAttribute('role') === 'dialog';
        document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}));
        const closed = document.getElementById('modal').hidden;
        return !emptyObjStarted && zeroStarted && southLabel === 'S =' && grew && opened && closed;
    }""")


def run(browser, origin, width):
    context = browser.new_context(viewport={"width": width, "height": 844})
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin) else route.abort())
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(origin)
    result = page.evaluate("""async data => {
        const result=await importSave(JSON.stringify(data),{mode:'replace',dest:'file'});
        UI.tab='field';UI.fieldCache='GCAUDIT';render();return result;
    }""", FIXTURE)
    assert result["ok"], result
    assert page.locator("#card-GCAUDIT .stage .wp").count() == 1
    assert "Original waypoint description" in page.locator("#card-GCAUDIT .stage .wp").inner_text()
    assert page.locator("#card-GCAUDIT .wp").count() == 2
    assert page.get_by_text("Waypoints on the listing (1)", exact=True).count() == 1

    result = page.evaluate("""async () => importSave(JSON.stringify({
        code:'GCAUDIT',waypoints:[{prefix:'01',name:'Stop one',note:'Updated note',stage:'s1'}]
    }),{mode:'merge',dest:'file'})""")
    assert result["ok"], result
    wp = page.evaluate("C('GCAUDIT').waypoints")
    assert len(wp) == 2 and wp[0]["note"] == "Updated note"
    assert wp[0]["custom_waypoint_metadata"]["preserved"] and wp[0]["lat"] == 38.8

    reordered = page.evaluate("""() => {
        const c=C('GCAUDIT'),previous=c.stages;
        const text=stagesToText(previous).split('\\n\\n').reverse().join('\\n\\n');
        c.stages=textToStages(text,previous);remapStageInputs(c.code,previous,c.stages);
        return {ids:c.stages.map(s=>s.id),stage:c.stages[1],saved:prog(c.code).st.s1.in['0']};
    }""")
    assert reordered["ids"] == ["s2", "s1"]
    assert reordered["stage"]["custom_stage_metadata"]["preserved"]
    assert reordered["stage"]["inputs"][0]["id"] == "inputA"
    assert reordered["saved"] == "3"

    scoped = page.evaluate("buildSave('trip:audit-trip')")
    assert [c["code"] for c in scoped["caches"]] == ["GCAUDIT"]
    assert set(scoped["recovery"]) == {"GCAUDIT"}
    assert all(c["code"] == "GCAUDIT" for c in scoped["conflicts"])
    assert [im["id"] for im in scoped["media_archive"]] == ["audit-image"]
    assert "private_envelope_field" not in scoped
    assert page.evaluate("buildSave('all').private_envelope_field") == "Do not include in scoped export"

    # Unsafe identifiers and prototype keys must be rejected without mutating the saved library.
    invalid = page.evaluate("""async () => {
        const before=JSON.stringify(DB.caches);
        const bad=await importSave(JSON.stringify({code:'GC BAD <',name:'Bad'}),{mode:'merge',dest:'file'});
        const unsafe=await importSave('{"code":"GCBAD","__proto__":{}}',{mode:'merge',dest:'file'});
        return !bad.ok&&!unsafe.ok&&before===JSON.stringify(DB.caches);
    }""")
    assert invalid
    assert page.evaluate("safeWebURL('javascript:alert(1)') === ''")

    # Render cache is scoped to a synchronous pass, never shared across edits.
    assert page.evaluate("""() => {
        const p=PR('GCAUDIT');
        p.st.s1.in[0]='3';
        const a=withStageCache(()=>[stageResult('GCAUDIT','s1'),stageResult('GCAUDIT','s1')]);
        p.st.s1.in[0]='4';
        const b=withStageCache(()=>stageResult('GCAUDIT','s1'));
        return a[0]===a[1]&&a[0].M.A===3&&b.M.A===4;
    }""")

    assert page.evaluate("""async () => {
        const blob=new Blob(['test'],{type:'image/png'});
        const original=idb;
        idb=()=>Promise.reject(Error('Simulated IndexedDB failure'));
        let ok;
        try {ok=await imgPut('temporary-image',blob);} finally {idb=original;}
        const inMemory=!!(await imgGet('temporary-image'));
        const notStored=!(await imgGetStored('temporary-image'));
        const stored=await imgPut('audit-image',blob);
        return ok===false&&inMemory&&notStored&&stored===true;
    }""")
    check_image_backups(page)
    check_review_regressions(page)
    page.evaluate("UI.tab='data';render()")
    page.get_by_role("button", name="Erase everything in this browser").click()
    page.get_by_role("button", name="Tap again to erase everything").click()
    page.wait_for_function("Object.keys(DB.caches).length===0")
    assert page.evaluate("async () => !(await imgGet('audit-image')) && !(await imgGet('temporary-image'))")
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietServer, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH", "/usr/bin/chromium"), args=["--no-sandbox"])
            for width in (390, 1280):
                run(browser, "http://127.0.0.1:" + str(server.server_port), width)
            browser.close()
    finally:
        server.shutdown()
    print("PASS: waypoint preservation, stage identity, scoped export, import validation, render cache, offline image backup and media reset")
