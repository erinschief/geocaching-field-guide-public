"""On-demand private GitHub save sync: incremental split-media push/pull, atomic commits,
stale-SHA guard, replace/merge pull, secret isolation, PAT repo detect, sidebar search/footer.
Run: python tests/test_github_sync.py (requires playwright; CHROMIUM_PATH defaults to /usr/bin/chromium)."""
import base64, functools, http.server, json, os, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).parent))
from test_plan_map import fixture, QuietServer, ROOT


def main(browser, origin):
    # Simulated GitHub repository state (branch head, blobs by sha, files by path)
    repo = {'head': 'commit_0', 'blobs': {}, 'files': {}, 'large_mode': False}
    requests = []

    def put_blob(b64):
        sha = f'blob_{len(repo["blobs"]) + 1}'
        raw = base64.b64decode(b64)
        repo['blobs'][sha] = {'b64': b64, 'size': len(raw)}
        return sha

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
        # Git Data API
        if '/git/ref/heads/' in url and method == 'GET':
            return route.fulfill(status=200, content_type='application/json', body=json.dumps({'object': {'sha': repo['head']}}))
        if '/git/commits/' in url and method == 'GET':
            return route.fulfill(status=200, content_type='application/json', body=json.dumps({'sha': repo['head'], 'tree': {'sha': 'tree_0'}}))
        if '/git/blobs/' in url and method == 'GET':
            sha = url.split('/git/blobs/')[1].split('?')[0]
            b = repo['blobs'].get(sha)
            if not b:
                return route.fulfill(status=404, content_type='application/json', body=json.dumps({'message': 'Not Found'}))
            return route.fulfill(status=200, content_type='application/json', body=json.dumps({'sha': sha, 'encoding': 'base64', 'content': b['b64']}))
        if url.endswith('/git/blobs') and method == 'POST':
            body = json.loads(route.request.post_data)
            sha = put_blob(body['content'])
            return route.fulfill(status=201, content_type='application/json', body=json.dumps({'sha': sha}))
        if url.endswith('/git/trees') and method == 'POST':
            body = json.loads(route.request.post_data)
            for entry in body.get('tree', []):
                repo['files'][entry['path']] = entry['sha']
            return route.fulfill(status=201, content_type='application/json', body=json.dumps({'sha': f'tree_{len(requests)}'}))
        if url.endswith('/git/commits') and method == 'POST':
            return route.fulfill(status=201, content_type='application/json', body=json.dumps({'sha': f'commit_{len(requests)}'}))
        if '/git/refs/heads/' in url and method == 'PATCH':
            body = json.loads(route.request.post_data)
            repo['head'] = body['sha']
            return route.fulfill(status=200, content_type='application/json', body=json.dumps({'object': {'sha': repo['head']}}))
        # Contents API
        if '/contents/' in url:
            path = url.split('/contents/')[1].split('?')[0]
            if method == 'GET':
                if path == 'media':
                    items = [{'name': p.split('/')[-1], 'path': p, 'sha': sha, 'size': repo['blobs'][sha]['size']}
                             for p, sha in repo['files'].items() if p.startswith('media/')]
                    if not items:
                        return route.fulfill(status=404, content_type='application/json', body=json.dumps({'message': 'Not Found'}))
                    return route.fulfill(status=200, content_type='application/json', body=json.dumps(items))
                sha = repo['files'].get(path)
                if not sha:
                    return route.fulfill(status=404, content_type='application/json', body=json.dumps({'message': 'Not Found'}))
                b = repo['blobs'][sha]
                return route.fulfill(status=200, content_type='application/json', body=json.dumps({
                    'sha': sha, 'encoding': 'base64', 'content': '' if repo['large_mode'] else b['b64'], 'size': b['size']
                }))
            if method == 'PUT':
                body = json.loads(route.request.post_data)
                cur_sha = repo['files'].get(path)
                if cur_sha and body.get('sha') != cur_sha:
                    return route.fulfill(status=409, content_type='application/json', body=json.dumps({'message': 'SHA mismatch'}))
                new_sha = put_blob(body['content'])
                repo['files'][path] = new_sha
                return route.fulfill(status=200, content_type='application/json', body=json.dumps({'content': {'sha': new_sha}}))
        return route.abort()

    ctx = browser.new_context(viewport={'width': 900, 'height': 900}, reduced_motion='reduce')
    ctx.route('**/*', handle_route)
    page = ctx.new_page(); errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    data = fixture()
    data['ui']['tab'] = 'data'
    data['ui']['cartoKey'] = 'carto_private_key_ok'
    page.goto(origin); page.evaluate('(d)=>localStorage.setItem("gfs2",JSON.stringify(d))', data); page.reload()

    # 0. Settings section order & nothing syncs automatically on load
    order = page.evaluate("[...document.querySelectorAll('#app > .panel')].map(e=>e.id || (e.textContent.includes('Save health')?'save-health':e.textContent.includes('Erase everything')?'erase':'other'))")
    assert order[:6] == ['gh-sync', 'sec-import-panel', 'sec-export-panel', 'save-health', 'sec-offline-panel', 'sec-guide-panel'], order
    assert page.evaluate("!document.getElementById('sec-import').open && !document.getElementById('sec-export').open")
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

    # 2. First push uploads 1 new photo to media/img_sync.png + lightweight text save in ONE atomic commit
    page.evaluate("""async ()=>{
      const cv=document.createElement('canvas');cv.width=32;cv.height=32;const g=cv.getContext('2d');g.fillStyle='#0e8a4e';g.fillRect(0,0,32,32);
      const blob=await new Promise(r=>cv.toBlob(r,'image/png'));
      await imgPut('img_sync', blob);
      C('GCONE').images=[{id:'img_sync', name:'pin.png', caption:'', kind:'', qid:'', w:32, h:32, bytes:blob.size, modified:'2026-12-23T01:00:00Z'}];
      save();
    }""")
    page.locator('#gh-sync [data-act="gh-push"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('✓ Save pushed') && document.getElementById('gh-status')?.textContent?.includes('1 new/updated photo')")
    assert 'media/img_sync.png' in repo['files'] and 'geocache-field-save.json' in repo['files']
    save_sha = repo['files']['geocache-field-save.json']
    pushed_text = base64.b64decode(repo['blobs'][save_sha]['b64']).decode('utf-8')
    assert 'github_pat_TEST_SECRET_12345' not in pushed_text, 'Token must never be pushed!'
    assert 'data:image/' not in pushed_text, 'Save JSON must be lightweight text-only (no inline base64 images)!'
    pushed = json.loads(pushed_text)
    assert pushed['version'] == 3
    assert pushed['settings']['apiKeys']['carto'] == 'carto_private_key_ok'
    assert 'img_sync' in pushed['sync_media']

    # 2b. Second push after text-only edit uploads ZERO image blobs!
    blob_posts_before = sum(1 for m, u, _ in requests if m == 'POST' and u.endswith('/git/blobs'))
    page.evaluate("PR('GCONE').notes='Updated note only'; save();")
    page.locator('#gh-sync [data-act="gh-push"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('✓ Save pushed') && document.getElementById('gh-status')?.textContent?.includes('0 new photos, 1 unchanged')")
    blob_posts_after = sum(1 for m, u, _ in requests if m == 'POST' and u.endswith('/git/blobs'))
    assert blob_posts_after == blob_posts_before, 'Text-only push must not re-upload unchanged images!'

    # 3. Stale SHA protection: another device adds GCREMOTE + a new photo img_remote
    remote_png_b64 = base64.b64encode(b'\x89PNG\r\n\x1a\nFAKE_REMOTE_IMAGE_BYTES').decode('ascii')
    remote_img_sha = put_blob(remote_png_b64)
    repo['files']['media/img_remote.png'] = remote_img_sha
    save_sha = repo['files']['geocache-field-save.json']
    pushed = json.loads(base64.b64decode(repo['blobs'][save_sha]['b64']).decode('utf-8'))
    pushed['caches'].append({
        'code': 'GCREMOTE', 'name': 'From Laptop', 'type': 'Traditional',
        'lat': 38.95, 'lon': -77.10, 'coords': 'N 38 57.000 W 077 06.000',
        'description': 'Added on laptop', 'stages': [], 'questions': [],
        'images': [{'id': 'img_remote', 'name': 'remote.png', 'caption': '', 'kind': '', 'qid': '', 'bytes': len(b'\x89PNG\r\n\x1a\nFAKE_REMOTE_IMAGE_BYTES'), 'modified': '2026-12-23T02:00:00Z'}],
        'waypoints': [], 'links': [], 'policy': []
    })
    pushed['sync_media']['img_remote'] = {'path': 'media/img_remote.png', 'sha': remote_img_sha, 'type': 'image/png', 'bytes': len(b'\x89PNG\r\n\x1a\nFAKE_REMOTE_IMAGE_BYTES'), 'modified': '2026-12-23T02:00:00Z'}
    newer_save_sha = put_blob(base64.b64encode(json.dumps(pushed).encode('utf-8')).decode('ascii'))
    repo['files']['geocache-field-save.json'] = newer_save_sha
    repo['large_mode'] = True

    puts_before = sum(1 for m, _, _ in requests if m in ('PUT', 'PATCH'))
    page.locator('#gh-sync [data-act="gh-push"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('Pull from GitHub first')")
    assert sum(1 for m, _, _ in requests if m in ('PUT', 'PATCH')) == puts_before, 'Stale push must not write!'

    # 4. Default pull REPLACES local changes and downloads ONLY the 1 missing photo (skipping img_sync!)
    page.evaluate("DB.caches.GCLOCALONLY = {code:'GCLOCALONLY', name:'Local Only', type:'Traditional', lat:38.8, lon:-77.0, coords:'', description:'', stages:[], questions:[], images:[], waypoints:[], links:[], policy:[]}; save();")
    blob_gets_before = sum(1 for m, u, _ in requests if m == 'GET' and '/git/blobs/' in u)
    page.locator('[data-act="gh-pull"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('1 photo downloaded, 1 already on device')")
    assert page.evaluate("!!C('GCREMOTE') && !C('GCLOCALONLY')")
    assert page.evaluate("async()=>!!(await imgGetStored('img_remote'))")
    # Only 2 blob GETs: 1 for large_mode save JSON + 1 for img_remote (NOT img_sync!)
    blob_gets_after = sum(1 for m, u, _ in requests if m == 'GET' and '/git/blobs/' in u)
    assert blob_gets_after - blob_gets_before == 2, (blob_gets_before, blob_gets_after)

    # 4b. Checking 'Merge with local save on pull' keeps local-only caches and downloads 0 photos (both already on device!)
    page.evaluate("DB.caches.GCLOCALKEEP = {code:'GCLOCALKEEP', name:'Keep Me', type:'Traditional', lat:38.8, lon:-77.0, coords:'', description:'', stages:[], questions:[], images:[], waypoints:[], links:[], policy:[]}; save();")
    page.locator('#gh-merge-pull').check()
    page.locator('[data-act="gh-pull"]').click()
    page.wait_for_function("document.getElementById('gh-status')?.textContent?.includes('0 photos downloaded, 2 already on device')")
    assert page.evaluate("!!C('GCREMOTE') && !!C('GCLOCALKEEP')")

    # 4c. Sidebar search by title & GC code + sidebar GitHub sync footer
    page.locator('[data-act="drawer"]').first.click()
    assert 'sync connected' in page.locator('#drawer-sync').inner_text().lower()
    assert page.locator('#drawer-sync [data-act="gh-push"]').count() == 1
    assert page.locator('#drawer-sync [data-act="gh-pull"]').count() == 1
    assert '✓ Save pulled' in page.locator('#dgh-status').inner_text() and page.locator('#dgh-prog').count() == 1 and page.locator('#gh-prog').count() == 1
    page.locator('#dsearch').fill('GCREMOTE')
    assert page.locator('#dsearch-results [data-act="drawer-open"][data-code="GCREMOTE"]').count() == 1
    page.locator('#dsearch').fill('From Laptop')
    page.locator('#dsearch-results [data-act="drawer-open"][data-code="GCREMOTE"]').click()
    assert page.evaluate("UI.tab === 'field' && UI.fieldCache === 'GCREMOTE'")
    page.locator('#t-data').click()

    # 5. Connected UI collapses settings + has direct GitHub link; Disconnect erases credentials
    assert 'sync connected' in page.locator('#gh-sync').inner_text().lower()
    assert page.locator('#gh-sync a[href="https://github.com/settings/personal-access-tokens/new"]').count() == 1
    assert page.evaluate("!document.getElementById('gh-settings').open")
    page.locator('#gh-settings > summary').click()
    page.locator('[data-act="gh-disconnect"]').click()
    page.wait_for_timeout(100)
    assert page.evaluate("localStorage.getItem('gfs2:gh')") is None
    assert page.locator('#gh-sync [data-act="gh-push"]').count() == 0

    # 6. Auto-detect repo & branch from token alone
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
