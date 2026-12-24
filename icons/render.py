"""Render icons/icon.svg at 512x512 and downscale cleanly to PNG sizes for iOS & web manifest.
Run: python icons/render.py"""
import io, os
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright

here = Path(__file__).parent
svg = (here / 'icon.svg').read_text()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
    pg = b.new_page(viewport={'width': 512, 'height': 512})
    pg.set_content(f'<html style="background:transparent"><body style="margin:0;background:transparent">{svg}</body></html>')
    png512 = pg.screenshot(omit_background=True)
    pg.close()
    b.close()

(here / 'icon-512.png').write_bytes(png512)
im512 = Image.open(io.BytesIO(png512))
for size, name in [(192, 'icon-192.png'), (180, 'apple-touch-icon.png')]:
    im512.resize((size, size), Image.LANCZOS).save(here / name, format='PNG')
