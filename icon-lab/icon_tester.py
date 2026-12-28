#!/usr/bin/env python3
"""Local Home Screen icon tester for iOS & Android (zero external dependencies).

Run on your laptop (same Wi-Fi as your phone):
    python3 icon-lab/icon_tester.py

Then open the printed http://<your-ip>:8080 URL in Safari on your phone,
pick any sample or upload your own PNG, optionally set a short title, and
tap Share -> Add to Home Screen.
"""
import argparse
import html
import http.server
import json
import socket
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"
STATE = {
    "version": int(time.time()),
    "title": "Icon Test",
    "active_name": "",
    "icon_bytes": b"",
    "mime": "image/png",
}


def load_sample(name: str) -> bool:
    p = (SAMPLES_DIR / Path(name).name).resolve()
    if p.parent != SAMPLES_DIR.resolve() or not p.is_file():
        return False
    STATE["icon_bytes"] = p.read_bytes()
    STATE["active_name"] = p.name
    STATE["mime"] = "image/png"
    STATE["version"] += 1
    return True


def list_samples():
    if not SAMPLES_DIR.is_dir():
        return []
    return sorted(p.name for p in SAMPLES_DIR.glob("*.png"))


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def render_page() -> str:
    v = STATE["version"]
    title = html.escape(STATE["title"])
    active = html.escape(STATE["active_name"] or "uploaded.png")
    samples = list_samples()
    cards = "".join(
        f'<button class="sample {"on" if name == STATE["active_name"] else ""}" '
        f'onclick="pick({json.dumps(name)})">'
        f'<img src="/samples/{html.escape(name)}" alt="">'
        f'<span>{html.escape(name.replace(".png", ""))}</span></button>'
        for name in samples
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{title}</title>
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="{title}">
<link rel="apple-touch-icon" href="/apple-touch-icon.png?v={v}">
<link rel="icon" href="/apple-touch-icon.png?v={v}" type="{STATE['mime']}">
<style>
  :root {{ --bg:#f2f5f2; --card:#fff; --text:#1b1f24; --muted:#5c6860; --line:#d8e2d8; --accent:#0e8a4e; }}
  @media (prefers-color-scheme:dark) {{ :root {{ --bg:#101512; --card:#18201b; --text:#e8eee9; --muted:#97a79c; --line:#29362e; --accent:#45c98a; }} }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:16px; font-family:-apple-system,system-ui,sans-serif; background:var(--bg); color:var(--text); max-width:640px; margin:0 auto; }}
  h1 {{ font-size:20px; margin:4px 0 8px; }}
  .panel {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:14px; margin-bottom:14px; }}
  .previews {{ display:flex; gap:18px; justify-content:center; padding:8px 0; }}
  .sq {{ width:112px; height:112px; border-radius:26px; overflow:hidden; display:grid; place-items:center; box-shadow:0 4px 14px rgba(0,0,0,.22); }}
  .sq.light {{ background:#ffffff; }} .sq.dark {{ background:#1c1c1e; }}
  .sq img {{ width:100%; height:100%; object-fit:contain; }}
  .cap {{ text-align:center; font-size:12px; color:var(--muted); margin-top:6px; }}
  .row {{ display:flex; gap:8px; align-items:center; margin-top:10px; }}
  input[type=text] {{ flex:1; font:inherit; font-size:16px; padding:9px 11px; border:1px solid var(--line); border-radius:10px; background:var(--bg); color:var(--text); }}
  .btn {{ font:inherit; font-size:14px; font-weight:600; padding:9px 14px; border-radius:10px; border:1px solid var(--line); background:var(--card); color:var(--text); cursor:pointer; }}
  .btn.pri {{ background:var(--accent); border-color:var(--accent); color:#fff; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(130px,1fr)); gap:10px; margin-top:10px; }}
  .sample {{ display:flex; flex-direction:column; align-items:center; gap:6px; padding:10px; border:2px solid var(--line); border-radius:12px; background:var(--bg); color:var(--text); cursor:pointer; font:inherit; font-size:12px; text-align:center; }}
  .sample.on {{ border-color:var(--accent); }}
  .sample img {{ width:68px; height:68px; border-radius:16px; background:#fff; object-fit:contain; }}
  .note {{ font-size:13px; color:var(--muted); line-height:1.45; margin:6px 0 0; }}
</style>
</head>
<body>
  <h1>Home Screen Icon Tester</h1>
  <div class="panel">
    <div class="previews">
      <div><div class="sq light"><img src="/apple-touch-icon.png?v={v}" alt=""></div><div class="cap">Light preview</div></div>
      <div><div class="sq dark"><img src="/apple-touch-icon.png?v={v}" alt=""></div><div class="cap">Dark preview</div></div>
    </div>
    <p class="note" style="text-align:center">Active: <b>{active}</b> · Version <code>v={v}</code></p>
    <div class="row">
      <input type="text" id="t" value="{title}" placeholder="Home Screen label (e.g. Icon 1)">
      <button class="btn" onclick="setTitle()">Set label</button>
    </div>
    <div class="row">
      <label class="btn pri" style="width:100%;text-align:center">Upload custom PNG…<input type="file" accept="image/png,image/jpeg,image/webp" hidden onchange="uploadFile(this.files[0])"></label>
    </div>
    <p class="note">After picking or uploading an icon, the page reloads with a fresh <code>?v=</code> URL. Tap Safari’s <b>Share → Add to Home Screen</b> to test it on your phone.</p>
  </div>
  <div class="panel">
    <b>Built-in mockup variations</b>
    <div class="grid">{cards}</div>
  </div>
<script>
async function pick(name) {{
  await fetch('/select', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{name}})}});
  location.reload();
}}
async function setTitle() {{
  const title = document.getElementById('t').value.trim() || 'Icon Test';
  await fetch('/title', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{title}})}});
  location.reload();
}}
async function uploadFile(file) {{
  if (!file) return;
  const buf = await file.arrayBuffer();
  await fetch('/upload?name=' + encodeURIComponent(file.name), {{
    method: 'POST',
    headers: {{'Content-Type': file.type || 'image/png'}},
    body: buf
  }});
  location.reload();
}}
</script>
</body>
</html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"  {self.address_string()} - {fmt % args}")

    def send_bytes(self, code: int, content_type: str, data: bytes):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self.send_bytes(200, "text/html; charset=utf-8", render_page().encode("utf-8"))
        elif parsed.path == "/apple-touch-icon.png":
            self.send_bytes(200, STATE["mime"], STATE["icon_bytes"])
        elif parsed.path.startswith("/samples/"):
            name = Path(parsed.path[len("/samples/"):]).name
            p = (SAMPLES_DIR / name).resolve()
            if p.parent == SAMPLES_DIR.resolve() and p.is_file():
                self.send_bytes(200, "image/png", p.read_bytes())
            else:
                self.send_bytes(404, "text/plain", b"Not found")
        else:
            self.send_bytes(404, "text/plain", b"Not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length > 0 else b""
        if parsed.path == "/select":
            data = json.loads(body.decode("utf-8"))
            ok = load_sample(data.get("name", ""))
            self.send_bytes(200 if ok else 404, "application/json", json.dumps({"ok": ok}).encode())
        elif parsed.path == "/title":
            data = json.loads(body.decode("utf-8"))
            STATE["title"] = str(data.get("title") or "Icon Test").strip()[:40]
            STATE["version"] += 1
            self.send_bytes(200, "application/json", b'{"ok":true}')
        elif parsed.path == "/upload":
            qs = parse_qs(parsed.query)
            name = (qs.get("name") or ["uploaded.png"])[0]
            if not body:
                self.send_bytes(400, "application/json", b'{"ok":false}')
                return
            STATE["icon_bytes"] = body
            STATE["active_name"] = Path(name).name
            STATE["mime"] = self.headers.get("Content-Type", "image/png").split(";")[0]
            STATE["version"] += 1
            self.send_bytes(200, "application/json", b'{"ok":true}')
        else:
            self.send_bytes(404, "text/plain", b"Not found")


def main():
    ap = argparse.ArgumentParser(description="Local Home Screen icon tester server")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    samples = list_samples()
    if samples:
        load_sample(samples[0])
    server = http.server.ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    ip = lan_ip()
    print(f"\nHome Screen Icon Tester running!")
    print(f"  On this laptop: http://127.0.0.1:{args.port}")
    print(f"  On your phone:  http://{ip}:{args.port}   (same Wi-Fi)")
    print("  Press Ctrl+C to stop.\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
