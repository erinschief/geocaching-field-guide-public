"""Render icons/icon.svg to transparent PNG sizes used by iOS & the web manifest. Run: python icons/render.py"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
here = Path(__file__).parent; svg = (here / 'icon.svg').read_text()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
    for size, name in [(180, 'apple-touch-icon.png'), (192, 'icon-192.png'), (512, 'icon-512.png')]:
        pg = b.new_page(viewport={'width': size, 'height': size})
        pg.set_content(f'<html style="background:transparent"><body style="margin:0;background:transparent">{svg.replace("width=\"512\" height=\"512\"", f"width=\"{size}\" height=\"{size}\"")}</body></html>')
        pg.screenshot(path=str(here / name), omit_background=True); pg.close()
    # Render a side-by-side preview of the actual generated icon-512.png on light & dark backgrounds
    import base64
    b64 = base64.b64encode((here / 'icon-512.png').read_bytes()).decode('ascii')
    pg = b.new_page(viewport={'width': 560, 'height': 280})
    pg.set_content(f'''<body style="margin:0;display:flex;gap:24px;padding:24px;background:#777;align-items:center;justify-content:center">
      <div style="width:220px;height:220px;border-radius:48px;background:#ffffff;display:grid;place-items:center"><img src="data:image/png;base64,{b64}" width="220" height="220"></div>
      <div style="width:220px;height:220px;border-radius:48px;background:#1c1c1e;display:grid;place-items:center"><img src="data:image/png;base64,{b64}" width="220" height="220"></div>
    </body>''')
    pg.screenshot(path='/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/bd49795f-5f62-4baf-bbec-6089c1eb6aba/scratch/icon_preview.png'); pg.close()
    b.close()
