"""Render icons/icon.svg to the PNG sizes used by the manifest. Run: python icons/render.py"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
here = Path(__file__).parent; svg = (here / 'icon.svg').read_text()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
    for size, name in [(180, 'apple-touch-icon.png'), (192, 'icon-192.png'), (512, 'icon-512.png')]:
        pg = b.new_page(viewport={'width': size, 'height': size})
        pg.set_content(f'<body style="margin:0">{svg.replace("width=\"512\" height=\"512\"", f"width=\"{size}\" height=\"{size}\"")}</body>')
        pg.screenshot(path=str(here / name)); pg.close()
    b.close()
