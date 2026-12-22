"""Input arithmetic ("calc:" operations) - parsing, trace under the field, carry-forward to later stages.
Run: python tests/test_calculator.py (requires playwright; CHROMIUM_PATH defaults to /usr/bin/chromium)."""
import functools, http.server, os, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
sys.path.insert(0, str(Path(__file__).parent))
from test_plan_map import fixture, QuietServer, ROOT

STAGES = """[{id:'s1',title:'Count the windows',inputs:[{l:'Windows',L:'A',num:true,ops:['×2','+3']}]},
 {id:'s2',title:'Final',inputs:[],N:'38 52.A',W:'077 01.A'}]"""


def main(browser, origin):
    ctx = browser.new_context(viewport={'width': 800, 'height': 900}, reduced_motion='reduce')
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(origin) else r.abort())
    page = ctx.new_page(); errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    data = fixture(); data['ui']['tab'] = 'field'
    page.goto(origin); page.evaluate('(d)=>localStorage.setItem("gfs2",JSON.stringify(d))', data); page.reload()
    ev = page.evaluate
    # --- parsing
    assert ev("parseOp('×2')") == {'op': 'multiply', 'value': 2}
    assert ev("parseOp('*2')") == ev("parseOp('x2')") == ev("parseOp('×2')")
    assert ev("parseOp('-3').op") == 'subtract' and ev("parseOp('/4').op") == 'divide'
    assert ev("parseOp('÷0')") is None and ev("parseOp({op:'divide',value:0})") is None and ev("parseOp('foo')") is None
    assert ev("parseOp('digit sum')") == {'op': 'digitSum'} and ev("parseOp('last 2')") == {'op': 'last', 'n': 2}
    assert ev("parseOp('count e')") == {'op': 'count', 'char': 'e'} and ev("parseOp('alphabet')") == {'op': 'alphabet'}
    # --- trace + result
    assert ev("rawCalculation(withOps({L:'A',ops:['×2','+3']}),'47').values") == {'A': 97}
    assert ev("rawCalculation(withOps({L:'A',ops:['×2','+3']}),'47').trace") == '47 → ×2 = 94 → +3 = 97 · A = 97'
    assert ev("rawCalculation(withOps({L:'A',ops:['+0.1','+0.2']}),'0').values.A") == 0.3
    assert ev("rawCalculation(withOps({L:'A',ops:['÷4']}),'10').values.A") == 2.5
    assert ev("rawCalculation(withOps({L:'A',ops:['-10']}),'4').values.A") == -6
    assert ev("rawCalculation(withOps({L:'ABC',ops:['×2']}),'47').values") == {'A': 0, 'B': 9, 'C': 4}
    over = ev("rawCalculation(withOps({L:'ABC',ops:['×2']}),'999')")
    assert over['values'] == {} and 'does not fit' in over['trace'], over          # no partial value
    assert ev("rawCalculation(withOps({L:'A',ops:['×2']}),'abc').values") == {}      # non-numeric
    assert ev("rawCalculation(withOps({L:'A',ops:['digit sum','+1']}),'1234').values.A") == 11
    assert ev("rawCalculation(withOps({L:'A',ops:['letters','×2']}),'tree').values.A") == 8
    assert ev("rawCalculation(withOps({L:'A',ops:['count e']}),'eleven').values.A") == 3
    # --- text editor round trip
    txt = "# One\nin: Steps | A | num\ncalc: ×2, +3\nin: Other | B | num\n"
    st = ev("(t=>textToStages(t,[]))(%r)" % txt)
    assert st[0]['inputs'][0]['ops'] == ['×2', '+3'] and st[0]['inputs'][1]['ops'] == []
    back = ev("(t=>stagesToText(textToStages(t,[]),false))(%r)" % txt)
    assert 'calc: ×2, +3' in back and back.count('calc:') == 1, back
    removed = ev("(t=>{const a=textToStages(t,[]);a[0].id='s1';return textToStages(t.replace('calc: ×2, +3\\n',''),a)[0].inputs[0]})(%r)" % txt)
    assert not removed.get('transform') and removed['ops'] == [], removed
    for bad in ("# One\nin: A | A\ncalc: nonsense", "# One\ncalc: +1", "# One\nin: Free | | text\ncalc: +1"):
        assert ev("(t=>{try{textToStages(t,[]);return ''}catch(e){return e.message}})(%r)" % bad), bad
    # --- UI: trace under the field, result used by the next stage
    ev("""()=>{const c=C('GCTWO');c.stages=normStages(%s);save();UI.tab='field';UI.fieldCache='GCTWO';render();}""" % STAGES)
    page.evaluate("openPlanCache && 0"); page.evaluate("rerenderCard('GCTWO')")
    page.wait_for_selector('[data-sin="GCTWO|s1|0"]', state='attached')
    box = page.locator('[data-sin="GCTWO|s1|0"]')
    box.evaluate("e=>e.closest('details').open=true")
    box.fill('47')
    page.wait_for_timeout(200)
    trace = page.locator('[data-derived="GCTWO|s1|0"]').inner_text()
    assert '47 → ×2 = 94 → +3 = 97' in trace, trace
    assert 'Then ×2, +3' in page.locator('#card-GCTWO .calculation-hint').first.inner_text()
    r = ev("stageResult('GCTWO','s2')")
    assert abs(r['lat'] - (38 + 52.97 / 60)) < 1e-6 and abs(r['lon'] + (77 + 1.97 / 60)) < 1e-6, r
    box.fill('abc'); page.wait_for_timeout(100)
    assert ev("stageResult('GCTWO','s2').lat") is None
    # --- reload keeps ops and raw entry
    box.fill('47'); page.wait_for_timeout(500); page.reload()
    assert ev("C('GCTWO').stages[0].inputs[0].ops") == ['×2', '+3'] and ev("prog('GCTWO').st.s1.in[0]") == '47'
    assert not errors, errors
    ctx.close()


if __name__ == '__main__':
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietServer, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}/index.html'
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH', '/usr/bin/chromium'), args=['--no-sandbox'])
        main(b, base.rsplit('/', 1)[0]); b.close()
    server.shutdown(); print('calculator OK')
