"""Static check: home-screen icon files, manifest and <head> links exist and agree."""
import json, re
from pathlib import Path
root = Path(__file__).resolve().parents[1]
html = (root / 'index.html').read_text()
for rel in ('icon', 'apple-touch-icon', 'manifest'):
    m = re.search(rf'<link rel="{rel}" href="([^"]+)"', html); assert m, rel
    assert (root / m.group(1)).is_file(), m.group(1)
man = json.loads((root / 'manifest.webmanifest').read_text())
assert man['display'] == 'standalone' and man['start_url'] and man['name']
for icon in man['icons']: assert (root / icon['src']).is_file(), icon
assert {'192x192', '512x512'} <= {i['sizes'] for i in man['icons']}
print('manifest OK')
