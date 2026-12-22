"""On-demand private GitHub save sync: push, pull, stale-SHA guard, large-blob fallback, secret isolation, disconnect.
Run: python tests/test_github_sync.py (requires playwright; CHROMIUM_PATH defaults to /usr/bin/chromium)."""
import base64, functools, http.server, json, os, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).parent))
from test_plan_map import fixture, QuietServer, ROOT


def main(browser, origin):
    remote = {'exists': False, 'sha': '', 'content_b64': '', 'large_mode': False}
    requests = []

    def handle_route(route):
        url = route.request.url
        if url.startswith(origin):
            return route.continue_()
        if not url.startswith('https://api.github.com/'):
            return route.abort()
        method = route.request.method
        auth = route.request.headers.get('authorization', '')
        requests.append((method, url, auth))
        if auth != 'Bearer github_pat_TEST_SECRET_12345':
            return route.fulfill(status=401, content_type='application/json', body=json.dumps({'message': 'Bad credentials'}))
        if '/user/repos' in url and method == 'GET':
            return route.fulfill(status=200, content_type='application/json', body=json.dumps([{'full_name': 'erinschief/private-saves', 'default_branch': 'main', 'private': True}]))
        if '/git/blobs/' in url and method == 'GET':
            return route.fulfill(status=200, content_type='application/json', body=json.dumps({'sha': remote['sha'], 'encoding': 'base64', 'content': remote['content_b64']}))
        if '/contents/' in url and method == 'GET':
            if not remote['exists']:
                return route.fulfill(status=404, content_type='application/json', body=json.dumps({'message': 'Not Found'}))
            return route.fulfill(status=200, content_type='application/json', body=json.dumps({
                'sha': remote['sha'],
                'encoding': 'base64',
                'content': '' if remote['large_mode'] else remote['content_b64'],
                'size': len(remote['content_b64'])
            }))
        if '/contents/' in url and method == 'PUT':
            body = json.loads(route.request.post_data)
            if remote['exists'] and body.get('sha') != remote['sha']:
                return route.fulfill(status=409, content_type='application/json', body=json.dumps({'message': 'SHA mismatch'}))
            remote['exists'] = True
            remote['content_b64'] = body['content']
            remote['sha'] = 'sha_' + str(len(requests))
            return route.fulfill(status=200, content_type='application/json', body=json.dumps({'content': {'sha': remote['sha']}}))
        return route.abort()

    ctx = browser.new_context(viewport={'width': 900, 'height': 900}, reduced_motion='reduce')
    ctx.route('**/*', handle_route)
    page = ctx.new_page(); errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    data = fixture()
    data['ui']['tab'] = 'data'
    data['ui']['cartoKey'] = 'carto_private_key_ok'
    page.goto(origin); page.evaluate('(d)=>localStorage.setItem("gfs2",JSON.stringify(d))', data); page.reload()

    # 0. Settings section order: Sync -> Import (collapsed) -> Export (collapsed) -> Save health -> Save images offline -> What a cache needs
    order = page.evaluate("[...document.querySelectorAll('#app > .panel')].map(e=>e.id || (e.textContent.includes('Save health')?'save-health':e.textContent.includes('Erase everything')?'erase':'other'))")
    assert order[:6] == ['gh-sync', 'sec-import-panel', 'sec-export-panel', 'save-health', 'sec-offline-panel', 'sec-guide-panel'], order
    assert page.evaluate("!document.getElementById('sec-import').open && !document.getElementById('sec-export').open")
    # 0. Nothing syncs automatically on load
    assert requests == [], requests

    # 1. Configure connection and verify secret isolation
    page.locator('#gh-repo').fill('erinschief/private-saves')
    page.locator('#gh-branch').fill('main')
    page.locator('#gh-path').fill('geocache-field-save.json')
    page.locator('#gh-token').fill('github_pat_TEST_SECRET_12345')
    page.locator('[data-act="gh-save"]').click()
    page.wait_for_timeout(100)
    assert requests == [], 'Saving config must not trigger network requests'
    assert 'github_pat_TEST_SECRET_12345' not in page.evaluate("localStorage.getItem('gfs2')")
    assert 'github_pat_TEST_SECRET_12345' not in page.evaluate("JSON.stringify(buildSave('all'))")

    # 2. Push to new remote file (with an attached image)
    page.evaluate("""async ()=>{
      const cv=document.createElement('canvas');cv.width=32;cv.height=32;const g=cv.getContext('2d');g.fillStyle='#0e8a4e';g.fillRect(0,0,32,32);
      await imgPut('img_sync', await new Promise(r=>cv.toBlob(r,'image/png')));
      C('GCONE').images=[{id:'img_sync', name:'pin.png', caption:'', kind:'', qid:'', w:32, h:32}];
      save();
    }""")
    page.locator('#gh-sync [data-act="gh-push"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('Pushed')")
    assert remote['exists'] and remote['sha']
    pushed_text = base64.b64decode(remote['content_b64']).decode('utf-8')
    assert 'github_pat_TEST_SECRET_12345' not in pushed_text, 'Token must never be pushed!'
    pushed = json.loads(pushed_text)
    assert pushed['version'] == 3
    assert pushed['settings']['apiKeys']['carto'] == 'carto_private_key_ok'
    assert any(im.get('data', '').startswith('data:image/png;base64,') for c in pushed['caches'] for im in c.get('images', []))

    # 3. Stale SHA protection: simulate another device updating the remote file
    pushed['caches'].append({
        'code': 'GCREMOTE', 'name': 'From Laptop', 'type': 'Traditional',
        'lat': 38.95, 'lon': -77.10, 'coords': 'N 38 57.000 W 077 06.000',
        'description': 'Added on laptop', 'stages': [], 'questions': [], 'images': [], 'waypoints': [], 'links': [], 'policy': []
    })
    remote['content_b64'] = base64.b64encode(json.dumps(pushed).encode('utf-8')).decode('ascii')
    remote['sha'] = 'sha_remote_newer'
    remote['large_mode'] = True  # also exercise >1 MB git/blobs fallback!

    puts_before = sum(1 for m, _, _ in requests if m == 'PUT')
    page.locator('#gh-sync [data-act="gh-push"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('Pull from GitHub first')")
    puts_after = sum(1 for m, _, _ in requests if m == 'PUT')
    assert puts_after == puts_before, 'Stale push must not send PUT'

    # 4. Default pull REPLACES local changes (local-only cache GCLOCALONLY is overwritten)
    page.evaluate("DB.caches.GCLOCALONLY = {code:'GCLOCALONLY', name:'Local Only', type:'Traditional', lat:38.8, lon:-77.0, coords:'', description:'', stages:[], questions:[], images:[], waypoints:[], links:[], policy:[]}; save();")
    page.locator('[data-act="gh-pull"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('replaced local')")
    assert page.evaluate("!!C('GCREMOTE') && !C('GCLOCALONLY')")
    assert any('/git/blobs/sha_remote_newer' in u for _, u, _ in requests)

    # 4b. Checking 'Merge with local save on pull' keeps local-only caches on pull
    page.evaluate("DB.caches.GCLOCALKEEP = {code:'GCLOCALKEEP', name:'Keep Me', type:'Traditional', lat:38.8, lon:-77.0, coords:'', description:'', stages:[], questions:[], images:[], waypoints:[], links:[], policy:[]}; save();")
    page.locator('#gh-merge-pull').check()
    page.locator('[data-act="gh-pull"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('merged')")
    assert page.evaluate("!!C('GCREMOTE') && !!C('GCLOCALKEEP')")

    # 4c. Sidebar search by title & GC code + sidebar GitHub sync footer
    page.locator('[data-act="drawer"]').first.click()
    assert 'sync connected' in page.locator('#drawer-sync').inner_text().lower()
    assert page.locator('#drawer-sync [data-act="gh-push"]').count() == 1
    assert page.locator('#drawer-sync [data-act="gh-pull"]').count() == 1
    assert 'Last synced:' in page.locator('#dgh-status').inner_text()
    page.locator('#dsearch').fill('GCREMOTE')
    assert page.locator('#dsearch-results [data-act="drawer-open"][data-code="GCREMOTE"]').count() == 1
    page.locator('#dsearch').fill('From Laptop')
    page.locator('#dsearch-results [data-act="drawer-open"][data-code="GCREMOTE"]').click()
    assert page.evaluate("UI.tab === 'field' && UI.fieldCache === 'GCREMOTE'")
    page.locator('#t-data').click()

    # 5. Now push succeeds with the updated SHA
    page.locator('#gh-sync [data-act="gh-push"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('Pushed')")
    assert sum(1 for m, _, _ in requests if m == 'PUT') == puts_before + 1

    # 5b. Connected UI collapses settings and shows Sync connected + latest update
    assert 'sync connected' in page.locator('#gh-sync').inner_text().lower()
    assert page.locator('#gh-sync a[href="https://github.com/settings/personal-access-tokens/new"]').count() == 1
    assert page.evaluate("!document.getElementById('gh-settings').open")
    # 6. Disconnect inside settings erases credentials
    page.locator('#gh-settings > summary').click()
    page.locator('[data-act="gh-disconnect"]').click()
    page.wait_for_timeout(100)
    assert page.evaluate("localStorage.getItem('gfs2:gh')") is None
    assert page.locator('#gh-sync [data-act="gh-push"]').count() == 0
    # 7. Auto-detect repo & branch from token alone
    page.locator('#gh-token').fill('github_pat_TEST_SECRET_12345')
    page.locator('[data-act="gh-detect"]').click()
    page.wait_for_function("document.getElementById('gh-repo')?.value === 'erinschief/private-saves'")
    assert page.locator('#gh-branch').input_value() == 'main'

    assert not errors, errors
    ctx.close()


if __name__ == '__main__':
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietServer, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}/index.html'
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
        main(b, base.rsplit('/', 1)[0]); b.close()
    server.shutdown(); print('github sync OK')
