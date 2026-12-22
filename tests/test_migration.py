"""Unified stages & questions: v2 -> v3 lossless migration, multi-stage EarthCache, no-location stages, buildMsg compilation.
Run: python tests/test_migration.py (requires playwright; CHROMIUM_PATH defaults to /usr/bin/chromium)."""
import functools, http.server, json, os, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).parent))
from test_plan_map import fixture, QuietServer, ROOT


def main(browser, origin):
    ctx = browser.new_context(viewport={'width': 800, 'height': 900}, reduced_motion='reduce')
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(origin) else r.abort())
    page = ctx.new_page(); errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(origin)

    # 1. v2 save with top-level questions (EarthCache) + Multi with owner_answers stage
    v2 = {
        'v': 2,
        'caches': {
            'GCEARTH': {
                'code': 'GCEARTH', 'name': 'Spring Geology', 'type': 'EarthCache', 'lat': 38.9, 'lon': -77.0,
                'coords': 'N 38 54.000 W 077 00.000', 'description': 'Look at the rocks.',
                'stages': [],
                'questions': [
                    {'id': 'q1', 'n': '1', 'title': 'Rock color', 'prompt': 'What color is the rock?', 'type': 'text'},
                    {'id': 'q2', 'n': '2', 'title': 'Grain size', 'prompt': 'Measure grain', 'type': 'text',
                     'answerFields': [{'id': 'mm', 'label': 'Width', 'type': 'number', 'unit': 'mm'}]},
                    {'id': 'q3', 'n': '3', 'title': 'Photo', 'prompt': 'Take a photo', 'type': 'image'},
                ],
                'images': [{'id': 'img1', 'name': 'photo.jpg', 'qid': 'q3'}],
                'waypoints': [], 'links': [], 'policy': []
            },
            'GCMULTI': {
                'code': 'GCMULTI', 'name': 'Old Multi', 'type': 'Multi', 'lat': 38.91, 'lon': -77.01,
                'coords': 'N 38 54.600 W 077 00.600', 'description': 'Two stages + owner verify.',
                'stages': [
                    {'id': 's1', 'title': 'Stage 1', 'inputs': [{'id': 'A', 'l': 'Count', 'L': 'A', 'num': True}], 'N': '38 54.60A', 'W': '077 00.600'},
                    {'id': 's2', 'title': 'Verify', 'owner_answers': True, 'inputs': [{'id': 'v1', 'l': 'Describe the plaque', 'kind': 'text'}]}
                ],
                'questions': [{'id': 'qf', 'n': '2', 'prompt': 'Who funded it?', 'type': 'text', 'final': True}],
                'images': [], 'waypoints': [], 'links': [], 'policy': []
            }
        },
        'trips': [],
        'prog': {
            'GCEARTH': {'ans': {'q1': 'Gray granite', 'q2': {'mm': '4'}, 'q3': 'Photo will be attached to log!'}},
            'GCMULTI': {'st': {'s1': {'in': {'0': '5'}, 'done': True}, 's2': {'in': {'0': 'Bronze tablet'}, 'done': False}}, 'ans': {'qf': 'City Council'}}
        },
        'ui': {'tab': 'field', 'fieldCache': 'GCEARTH', 'mapProvider': 'off', 'lastExport': 9999999999999}
    }
    page.evaluate('(d)=>localStorage.setItem("gfs2",JSON.stringify(d))', v2)
    page.reload()
    ev = page.evaluate

    # Verify v2 -> v3 migration on load
    assert ev("DB.v") == 3
    assert ev("C('GCEARTH').questions.length") == 0
    assert ev("C('GCEARTH').stages.length") == 1
    assert ev("C('GCEARTH').stages[0].questions.map(q=>q.id)") == ['q1', 'q2', 'q3']
    assert ev("prog('GCEARTH').ans.q1") == 'Gray granite'
    assert ev("prog('GCEARTH').ans.q2.mm") == '4'
    assert ev("C('GCEARTH').images[0].qid") == 'q3'
    assert ev("DB.recovery.GCEARTH.length") >= 1
    assert ev("MIGRATION_REPORT && MIGRATION_REPORT.caches === 2 && MIGRATION_REPORT.questions === 5")

    # Verify Multi owner_answers + top-level final question merged without loss
    assert ev("C('GCMULTI').questions.length") == 0
    assert ev("C('GCMULTI').stages[0].inputs.length") == 1
    assert ev("C('GCMULTI').stages[1].inputs.length") == 0
    m_qs = ev("C('GCMULTI').stages[1].questions")
    assert len(m_qs) == 2, m_qs
    assert ev("prog('GCMULTI').ans[C('GCMULTI').stages[1].questions[0].id]") == 'Bronze tablet'
    assert ev("prog('GCMULTI').ans.qf") == 'City Council'
    msg_multi = ev("buildMsg('GCMULTI')")
    assert 'Bronze tablet' in msg_multi and 'City Council' in msg_multi, msg_multi

    # Idempotency check: running migrateAllCaches again does nothing
    assert ev("migrateCacheQuestions(C('GCEARTH'), DB.prog.GCEARTH)") is None
    assert ev("migrateCacheQuestions(C('GCMULTI'), DB.prog.GCMULTI)") is None

    # 2. Multi-stage EarthCache with 2 questions per stage and a no_location stage
    ev("""()=>{
      DB.caches.GCEC3 = {
        code:'GCEC3', name:'Three Stop EC', type:'EarthCache', lat:38.9, lon:-77.0,
        coords:'N 38 54.000 W 077 00.000', description:'Multi-stage EarthCache',
        stages: normStages([
          {id:'s1', title:'Stop 1: Cliff', coords:'N 38 54.000 W 077 00.000', questions:[
            {id:'q1a', n:'1', prompt:'Layer thickness?', type:'text'},
            {id:'q1b', n:'2', prompt:'Texture?', type:'text'}
          ]},
          {id:'s2', title:'Stop 2: Summary (anywhere)', no_location:true, questions:[
            {id:'q2a', n:'1', prompt:'Compare the two rocks', type:'textarea'},
            {id:'q2b', n:'2', prompt:'Take a photo', type:'image'}
          ]}
        ]),
        questions:[], images:[], waypoints:[], links:[], policy:[]
      };
      UI.tab='field'; UI.fieldCache='GCEC3'; render();
    }""")
    # Stage 2 has no_location:true -> no location box inside stageloc
    assert ev("document.getElementById('stageloc-GCEC3-s2').innerHTML.trim()") == ''
    # Stage 1 cannot be completed until both questions are answered
    assert len(ev("stageMissingAnswers('GCEC3','s1')")) == 2
    page.locator('[data-ans="GCEC3|q1a"]').fill('12 cm')
    page.locator('[data-ans="GCEC3|q1b"]').fill('Coarse')
    assert ev("stageMissingAnswers('GCEC3','s1')") == []
    # Mark Stage 1 complete -> Next up shows Stage 2 with "No location for this stage."
    page.locator('label.stagecomplete:has([data-sdone="GCEC3|s1"])').click()
    page.wait_for_timeout(150)
    assert ev("prog('GCEC3').st.s1.done === true") and ev("stageLoc('GCEC3', 1) === null")
    # Answer Stage 2 questions and check compiled message
    page.evaluate("PR('GCEC3').ans.q2a='Sandstone vs shale'; PR('GCEC3').ans.q2b='Photo will be attached to log!'; refreshCard('GCEC3')")
    msg = ev("buildMsg('GCEC3')")
    assert 'Stage 1 · 1. 12 cm' in msg and 'Stage 1 · 2. Coarse' in msg, msg
    assert 'Stage 2 · 1. Sandstone vs shale' in msg and 'Stage 2 · 2. Photo will be attached to log!' in msg, msg

    # 3. Export v3 and re-import into a clean state
    exported = ev("JSON.stringify(buildSave('all'))")
    parsed = json.loads(exported)
    assert parsed['version'] == 3
    res = ev("(t)=>importSave(t, {mode:'replace', dest:'file'})", exported)
    assert res['ok'], res
    assert ev("C('GCEC3').stages.length === 2 && C('GCEC3').stages[1].no_location === true")
    assert ev("buildMsg('GCEC3')") == msg

    assert not errors, errors
    ctx.close()


if __name__ == '__main__':
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietServer, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}/index.html'
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
        main(b, base.rsplit('/', 1)[0]); b.close()
    server.shutdown(); print('migration OK')
