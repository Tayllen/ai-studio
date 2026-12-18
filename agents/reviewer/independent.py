"""A deterministic, non-generating reviewer. No model, tools, project imports or write access."""
import ast
import hashlib
import re
from pathlib import Path

DOMAINS = ('tenant_isolation','permissions','money','idempotency','concurrency','privacy')
CODE = {'.py','.dart','.java','.kt','.ts','.js','.tsx','.jsx','.mjs','.cjs','.vue','.php','.go','.rb','.rs','.swift'}
SECRET = re.compile(r'''(?i)\b(?:password|private_key|access_token|api_key|client_secret)\s*[:=]\s*['"][^'"\n]{8,}['"]''')
SKIP = re.compile(r'(?i)\b(?:test|it|describe)\.(?:only|skip)\s*\(')


def python_flags(raw):
    tree = ast.parse(raw)
    for item in ast.walk(tree):
        if not isinstance(item,ast.Call):
            continue
        fn = getattr(item.func,'attr',getattr(item.func,'id',''))
        if fn in ('execute','executemany','executescript') and item.args:
            query = item.args[0]
            if (isinstance(query,(ast.JoinedStr,ast.BinOp)) or
                    isinstance(query,ast.Call) and getattr(query.func,'attr',None)=='format'):
                yield item.lineno,'dynamic_sql'
        if fn in ('eval','exec'):
            yield item.lineno,'dynamic_execution'
        if any(k.arg=='shell' and isinstance(k.value,ast.Constant) and k.value.value is True for k in item.keywords):
            yield item.lineno,'shell_execution'
        if fn in ('skip','skipTest','skipIf','skipUnless'):
            yield item.lineno,'skipped_test'


def review(root, hashes):
    issues, scanned = [], 0
    for name, digest in sorted(hashes.items()):
        file = Path(root)/name
        if file.suffix.lower() not in CODE:
            continue
        if len(issues) >= 100:
            break
        scanned += 1
        def flag(line, rule):
            if len(issues) < 100:
                issues.append(dict(path=name, line=line, rule=rule))
        if file.resolve() != file or file.stat().st_nlink != 1 or file.stat().st_size > 2*1024**2:
            flag(0,'unreviewable_source')
            continue
        raw = file.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('source changed during review')
        try:
            text = raw.decode('utf-8')
            if file.suffix == '.py':
                for line, rule in python_flags(text):
                    flag(line,rule)
            for line, value in enumerate(text.splitlines(),1):
                if SECRET.search(value) or '-----BEGIN PRIVATE KEY-----' in value:
                    flag(line,'literal_secret')
                if name.startswith('tests/') and SKIP.search(value):
                    flag(line,'skipped_or_focused_test')
                if file.suffix in {'.js','.ts','.vue','.tsx','.jsx'} and re.search(r'\b(?:v-html\s*=|innerHTML\s*=)',value):
                    flag(line,'raw_html_sink')
        except (UnicodeError,SyntaxError,ValueError,RecursionError):
            flag(0,'unreviewable_source')
    return {'agent':'independent_static_v1','scanned':scanned,'findings':issues,
            'status':'blocked' if issues else 'passed'}


def signed_review(proof, business):
    if not proof or 'review.md' not in proof['files'] or (business and proof['signer']==business['signer']):
        return False
    facts = proof['facts']
    checks = facts.get('domains')
    return (isinstance(checks,dict) and set(checks)==set(DOMAINS) and all(v=='passed' for v in checks.values())
            and facts.get('independent') is True and type(facts.get('open_findings')) is int
            and facts.get('open_findings') == 0)
