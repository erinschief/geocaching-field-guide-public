"""Image viewer: swipe between images, zoom/pan, rotate (saved), swipe down to close, two-step delete.
Run: python tests/test_image_viewer.py (requires playwright; CHROMIUM_PATH defaults to /usr/bin/chromium)."""
import functools, http.server, os, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).parent))
from test_plan_map import fixture, QuietServer, ROOT

MAKE = """async ()=>{
  for (const [id,w,h,color] of [['ia',200,100,'#c33'],['ib',160,160,'#3c3'],['ic',120,200,'#33c']]) {
    const cv=document.createElement('canvas');cv.width=w;cv.height=h;const g=cv.getContext('2d');g.fillStyle=color;g.fillRect(0,0,w,h);
    g.fillStyle='#fff';g.fillRect(0,0,20,20);
    await imgPut(id, await new Promise(r=>cv.toBlob(r,'image/png')));
  }
}"""


def counter(page): return page.locator('#vwcount').inner_text()
def pose(page): return page.evaluate('VW.pose')


def drag(page, x0, y0, x1, y1, steps=8):
    page.mouse.move(x0, y0); page.mouse.down(); page.mouse.move(x1, y1, steps=steps); page.mouse.up(); page.wait_for_timeout(350)


def main(browser, origin):
    ctx = browser.new_context(viewport={'width': 800, 'height': 700}, reduced_motion='reduce')
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(origin) else r.abort())
    page = ctx.new_page(); errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    data = fixture(); data['ui']['tab'] = 'field'
    data['caches']['GCONE']['images'] = [dict(id=i, name=i, caption='', kind='', qid='', w=w, h=h) for i, w, h in [('ia', 200, 100), ('ib', 160, 160), ('ic', 120, 200)]]
    page.goto(origin); page.evaluate('(d)=>localStorage.setItem("gfs2",JSON.stringify(d))', data); page.reload()
    page.evaluate(MAKE)
    page.evaluate("openViewer('GCONE',0)"); page.wait_for_selector('#vwimg')
    page.wait_for_function("VW.nw>0")
    assert counter(page) == '1/3'
    assert page.locator('[data-act="vfit"]').count() == 0
    assert 'Close' not in page.locator('.vwbar').inner_text()
    assert page.locator('[data-act="vclose"] svg').count() == 1 and page.locator('[data-act="vrot"]').count() == 1
    box = page.locator('#vwstage').bounding_box(); cx, cy = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
    # swipe left/right between images
    drag(page, cx + 150, cy, cx - 150, cy); page.wait_for_function("VW.i===1"); assert counter(page) == '2/3'
    drag(page, cx - 150, cy, cx + 150, cy); page.wait_for_function("VW.i===0"); assert counter(page) == '1/3'
    drag(page, cx - 150, cy, cx + 150, cy); assert counter(page) == '1/3'   # no image before the first
    # double tap zooms in and out; when zoomed, horizontal drags pan rather than change image
    page.mouse.click(cx, cy); page.mouse.click(cx, cy); page.wait_for_timeout(100)
    assert abs(pose(page)['zoom'] - 3.5) < 0.01, pose(page)
    x0 = pose(page)['x']; drag(page, cx + 20, cy, cx - 20, cy)
    assert counter(page) == '1/3' and pose(page)['x'] != x0, (counter(page), pose(page))
    page.mouse.click(cx, cy); page.mouse.click(cx, cy); page.wait_for_timeout(100)
    assert pose(page)['zoom'] == 1, pose(page)
    # rotate, saved to the stored image
    page.locator('[data-act="vrot"]').click(); page.wait_for_function("!VW.busy"); page.wait_for_timeout(200)
    im = page.evaluate("C('GCONE').images[0]")
    assert (im['w'], im['h'], im['rotated']) == (100, 200, 90), im
    dims = page.evaluate("(async()=>{const b=await createImageBitmap(await imgGet('ia'));return [b.width,b.height]})()")
    assert dims == [100, 200], dims
    page.reload(); page.evaluate("openViewer('GCONE',0)"); page.wait_for_function("VW.nw>0")
    assert page.evaluate("VW.nw") == 100
    # trackpad pinch/wheel zoom scales gently with deltaY (not a 15% jump per tiny tick)
    page.evaluate("document.getElementById('vwstage').dispatchEvent(new WheelEvent('wheel',{deltaY:-4,ctrlKey:true,clientX:400,clientY:350,cancelable:true}))")
    z_tp = pose(page)['zoom']
    assert 1.01 < z_tp < 1.08, f'Trackpad zoom too sensitive: {z_tp}'
    page.evaluate("VW.pose={x:0,y:0,zoom:1}; vwApply(false);")
    # swipe down closes
    drag(page, cx, cy - 100, cx, cy + 200); page.wait_for_timeout(300)
    assert page.locator('.vw').count() == 0
    # short downward drag does not close
    page.evaluate("openViewer('GCONE',1)"); page.wait_for_function("VW.nw>0")
    drag(page, cx, cy, cx, cy + 40); assert page.locator('.vw').count() == 1
    # delete needs two presses and darkens after the first
    btn = page.locator('[data-act="vdel"]'); before = btn.evaluate("e=>getComputedStyle(e).backgroundColor")
    btn.click(); after = btn.evaluate("e=>getComputedStyle(e).backgroundColor")
    def lum(c): return sum(map(int, c[c.index('(')+1:-1].split(',')[:3]))
    assert lum(after) < lum(before), (before, after)
    assert page.evaluate("C('GCONE').images.length") == 3
    btn.click(); page.wait_for_timeout(200)
    assert page.evaluate("C('GCONE').images.length") == 2 and counter(page) == '2/2'
    # rotate an embedded/remote URL image (no local blob in IndexedDB): saves im.rotation on top of it
    page.evaluate("""()=>{
      const c=C('GCONE');
      c.images.push({id:'uremote', name:'Embedded', caption:'', kind:'', qid:'', url:'data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%22200%22 height=%22100%22><rect width=%22200%22 height=%22100%22 fill=%22%230e8a4e%22/></svg>'});
      save();
    }""")
    page.evaluate("openViewer('GCONE', C('GCONE').images.length - 1)"); page.wait_for_function("VW.nw>0")
    page.locator('[data-act="vrot"]').click(); page.wait_for_function("!VW.busy"); page.wait_for_timeout(100)
    assert page.evaluate("C('GCONE').images.at(-1).rotation") == 90
    assert 'rotate(90deg)' in page.evaluate("document.getElementById('vwimg').style.transform")
    assert page.evaluate("getComputedStyle(document.getElementById('vwrot')).touchAction") == 'manipulation'
    # swiping back to previous image and forward again keeps rotated embedded image at 90deg (no spin)
    drag(page, cx - 150, cy, cx + 150, cy); page.wait_for_function("VW.i === C('GCONE').images.length - 2")
    drag(page, cx + 150, cy, cx - 150, cy); page.wait_for_function("VW.i === C('GCONE').images.length - 1")
    assert 'rotate(90deg)' in page.evaluate("document.getElementById('vwimg').style.transform")
    # 2nd, 3rd, and 4th rotations advance monotonically to 360deg (never backwards to 0deg) while saving rotation=0
    for expected_deg in (180, 270, 360):
        page.locator('[data-act="vrot"]').click(); page.wait_for_function("!VW.busy"); page.wait_for_timeout(50)
        assert f'rotate({expected_deg}deg)' in page.evaluate("document.getElementById('vwimg').style.transform")
    assert page.evaluate("C('GCONE').images.at(-1).rotation") == 0
    # rotate once more so 90deg persists across reload
    page.locator('[data-act="vrot"]').click(); page.wait_for_function("!VW.busy"); page.wait_for_timeout(50)
    assert page.evaluate("C('GCONE').images.at(-1).rotation") == 90
    # tapping outside the rendered image bounds closes the preview
    st_box = page.locator('#vwstage').bounding_box()
    page.mouse.click(st_box['x'] + 6, st_box['y'] + 6)
    page.wait_for_timeout(150)
    assert page.locator('.vw').count() == 0
    page.reload(); page.evaluate("UI.tab='field'; UI.fieldCache='GCONE'; render();")
    assert page.evaluate("C('GCONE').images.at(-1).rotation") == 90
    assert 'rotate(90deg)' in page.evaluate('document.querySelector(\'img[data-imgid="uremote"]\').getAttribute("style") || ""')
    assert not errors, errors
    ctx.close()


if __name__ == '__main__':
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietServer, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}/index.html'
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
        main(b, base.rsplit('/', 1)[0]); b.close()
    server.shutdown(); print('image viewer OK')
