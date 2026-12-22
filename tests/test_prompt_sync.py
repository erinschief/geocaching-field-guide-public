"""Verify SAVE_SCHEMA, MODEL_PROCESSING_GUIDE, and AI_PROMPT document unified stages, ops math, and match gc_pull.py."""
import ast, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
html = (ROOT / 'index.html').read_text(encoding='utf-8')

m_schema = re.search(r'const SAVE_SCHEMA = (\{[^\n]+\});', html)
assert m_schema, 'SAVE_SCHEMA not found in index.html'
html_schema = json.loads(m_schema.group(1))

m_guide = re.search(r'const MODEL_PROCESSING_GUIDE = (\{[\s\S]*?\n\});', html)
assert m_guide, 'MODEL_PROCESSING_GUIDE not found in index.html'
html_guide = json.loads(m_guide.group(1))

m_prompt = re.search(r'const AI_PROMPT = `([\s\S]*?)`;\nfunction renderData', html)
assert m_prompt, 'AI_PROMPT not found in index.html'
ai_prompt = m_prompt.group(1)

# Required features documented in both AI_PROMPT and MODEL_PROCESSING_GUIDE
guide_text = json.dumps(html_guide)
for token in ('ops', 'no_location', 'stage.questions', 'digit sum', 'last N', 'version 3'):
    assert token in guide_text, f'Missing {token!r} in MODEL_PROCESSING_GUIDE'
for token in ('ops', 'no_location', 'stage.questions', 'digit sum', 'last N', 'version 3', 'NEVER duplicate'):
    assert token in ai_prompt, f'Missing {token!r} in AI_PROMPT'
assert 'questions' in html_schema['stages'] and 'no_location' in html_schema['stages']
assert 'ops' in html_schema['stageInputs']

# Cross-check against gc_pull.py when available in /tmp/gfg or sibling directory
for candidate in (Path('/tmp/gfg/gc_pull.py'), ROOT.parent / 'geocaching-field-guide' / 'gc_pull.py'):
    if candidate.is_file():
        tree = ast.parse(candidate.read_text(encoding='utf-8'))
        vals = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id in ('SAVE_SCHEMA', 'MODEL_PROCESSING_GUIDE'):
                    vals[node.targets[0].id] = ast.literal_eval(node.value)
        assert vals['SAVE_SCHEMA'] == html_schema, (vals['SAVE_SCHEMA'], html_schema)
        assert vals['MODEL_PROCESSING_GUIDE'] == html_guide, 'MODEL_PROCESSING_GUIDE mismatch with gc_pull.py'
        print(f'prompt sync OK (matched {candidate})')
        break
else:
    print('prompt sync OK (index.html only; gc_pull.py not checked out locally)')
