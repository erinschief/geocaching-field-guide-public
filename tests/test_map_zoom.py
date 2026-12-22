"""Map double-tap zoom and constant-size waypoint icons.
Run: python tests/test_map_zoom.py (requires playwright; CHROMIUM_PATH defaults to /usr/bin/chromium)."""
import functools, http.server, os, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).parent))
from test_plan_map import fixture, QuietServer, ROOT


def vbw(page):
    """Effective zoom level (the viewBox width alone resets whenever the tile level changes)."""
    return page.evaluate("(()=>{const s=document.getElementById('map');return +s.dataset.z+Math.log2(+s.dataset.basew/s.viewBox.baseVal.width)})()")


def run(browser, origin, touch, reduced=True):
    ctx = browser.new_context(viewport={'width': 390 if touch else 1280, 'height': 844}, is_mobile=touch, has_touch=touch, reduced_motion='reduce' if reduced else 'no-preference')
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(origin) else r.abort())
    page = ctx.new_page(); errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(origin)
    page.evaluate('(d)=>localStorage.setItem("gfs2",JSON.stringify(d))', fixture()); page.reload()
    page.wait_for_selector('#map')
    box = page.locator('#map').bounding_box()
    x, y = box['x'] + box['width'] * 0.5, box['y'] + box['height'] * 0.05
    w0 = vbw(page)
    if touch:
        page.touchscreen.tap(x, y); page.wait_for_timeout(80); page.touchscreen.tap(x, y)
    else:
        page.mouse.dblclick(x, y)
    page.wait_for_timeout(350)
    w1 = vbw(page)
    assert abs(w1 - (w0 + 1)) < 0.05, (touch, w0, w1)
    # live marker scaling during a wheel zoom: icon transform counter-scales the viewBox change
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.mouse.wheel(0, -300)
    page.wait_for_timeout(30)
    live = page.evaluate("""()=>{const s=document.getElementById('map');const r=s.viewBox.baseVal.width/+s.dataset.vbw;
      const g=[...s.querySelectorAll('.mk')].map(e=>e.getAttribute('transform')||'');return {r,g}}""")
    assert live['r'] < 1 and all(f'scale({live["r"]}' in t for t in live['g'] if t), live
    assert any(live['g']), live
    # live location dot also has .mk class, tight halo (9*k vs 5.5*k core), and scales live during zoom
    page.evaluate("MAP_LOC.pos={lat:38.90,lon:-77.04}; PLANZOOM=0; PLANPAN={x:0,y:0}; renderPlan();")
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.mouse.wheel(0, -300)
    page.wait_for_timeout(30)
    loc_check = page.evaluate("""()=>{
      const g=document.querySelector('#map [data-map-location="true"]');
      const halo=+g.querySelector('[data-map-location-halo]').getAttribute('r');
      const core=+g.querySelector('[data-map-location-core]').getAttribute('r');
      const hasMk=g.classList.contains('mk') && !!g.getAttribute('transform');
      const markPx=document.querySelector('#map [data-act="mapmark"] circle:not([fill="transparent"])')?.getBoundingClientRect()?.width || 0;
      return {ratio: halo/core, hasMk, markPx};
    }""")
    assert abs(loc_check['ratio'] - (9 / 5.5)) < 0.05 and loc_check['hasMk'], loc_check
    if not touch:
        assert loc_check['markPx'] < 22, f'Desktop icon too large: {loc_check}'
    page.wait_for_timeout(250)
    page.evaluate('PLANZOOM=0; PLANPAN={x:0,y:0}; renderPlan();')
    # Hit-target check: mobile uses tighter 12*k hit circle; desktop disables .mk-hit so only the icon shape itself is clickable
    hit_info = page.evaluate("""()=>{
      const hit=document.querySelector('#map [data-code="GCONE"] .mk-hit');
      const shape=document.querySelector('#map [data-code="GCONE"] circle:not(.mk-hit)');
      return {hitPe: getComputedStyle(hit).pointerEvents, hitR: +hit.getAttribute('r'), shapeR: +shape.getAttribute('r')};
    }""")
    assert abs(hit_info['hitR'] / hit_info['shapeR'] - 1.5) < 0.05, hit_info
    if not touch:
        assert hit_info['hitPe'] == 'none', hit_info
        # Clicking 12px away from center (outside the 8px circle shape) should NOT select GCONE on desktop
        hit_test = page.evaluate("""()=>{
          const el=document.querySelector('#map [data-code="GCONE"] circle:not(.mk-hit)');
          el.scrollIntoView({block:'center'});
          const r=el.getBoundingClientRect(), cx=r.left+r.width/2, cy=r.top+r.height/2;
          return {
            inside: !!document.elementFromPoint(cx, cy)?.closest('[data-code="GCONE"]'),
            outside: !!document.elementFromPoint(cx + r.width/2 + 4, cy)?.closest('[data-code="GCONE"]')
          };
        }""")
        assert hit_test['inside'] and not hit_test['outside'], hit_test
    assert not errors, errors
    ctx.close()


if __name__ == '__main__':
    handler = functools.partial(QuietServer, directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f'http://127.0.0.1:{server.server_port}/index.html'
    base = origin.rsplit('/', 1)[0]
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
        for touch in (False, True):
            run(b, base, touch, True)
        run(b, base, False, False)
        b.close()
    server.shutdown(); print('map zoom OK')
