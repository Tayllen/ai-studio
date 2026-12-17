"""Fail closed on missing, changed or unowned files; only rebase after acceptance."""
import hashlib
import json
from pathlib import Path

from core.v3.validator import valid_file_body
from core.v4.file_policy import UnsafeTemplate, is_env_template, read_env_template, safe_source_path
from core.v4.workspace_manager import MAX_FILE_BYTES


def _file(root, name, complete):
    if not safe_source_path(name):
        return None, 'unsafe_path'
    path = root / name
    try:
        if path.resolve() != path or path.is_symlink():
            return None, 'unsafe_path'
        if not complete:
            return None, 'unowned_file' if path.exists() else None
        if not path.is_file():
            return None, 'missing'
        if path.stat().st_size > MAX_FILE_BYTES:
            return None, 'oversized'
        if is_env_template(name):
            content = read_env_template(path)
        else:
            content = path.read_bytes()
            if not valid_file_body(name, content):
                return None, 'empty'
        return hashlib.sha256(content).hexdigest(), None
    except UnsafeTemplate:
        return None, 'unsafe_template'
    except (OSError, RuntimeError, ValueError):
        return None, 'unreadable'


def check_outputs(store, tasks, *, review=None, approved=None, verified=None, save=False):
    """review collects exact CLI-approved digests; approved never implies blanket trust."""
    root = Path(store.root).resolve()
    issues, updates = [], []
    for task in tasks:
        complete = task['status'] == 'completed'
        try:
            data = json.loads(task['result'] or '{}') if complete else {}
            expected = data.get('deliverable_sha256', {})
            if not isinstance(expected, dict) or expected.keys() - set(task['deliverables']):
                raise ValueError('invalid hash map')
        except (ValueError, TypeError, AttributeError):
            issues.append({'task': task['id'], 'reason': 'invalid_result'})
            continue
        hashes = {}
        for name in task['deliverables']:
            digest, reason = _file(root, name, complete)
            if complete and not reason:
                if digest != (approved or {}).get(name, expected.get(name)):
                    if review is not None:
                        review[name] = digest
                    else:
                        reason = 'modified' if name in expected else 'legacy_no_hash'
                hashes[name] = digest
                if verified is not None:
                    verified[name] = digest
            if reason:
                issues.append({'task': task['id'], 'file': name, 'reason': reason})
        if complete and hashes != expected and save:
            data['deliverable_sha256'] = hashes
            updates.append((json.dumps(data, ensure_ascii=False), task['id'], task['result']))
    if issues:
        affected = {item['task'] for item in issues}
        while True:
            more = {t['id'] for t in tasks if affected.intersection(t['dependencies'])} - affected
            if not more:
                break
            affected.update(more)
        return {'success': False, 'status': 'integrity_failed', 'issues': issues,
                'affected_tasks': sorted(affected)}
    if updates:
        if not approved or review is not None:
            raise RuntimeError('未授权的交付记录变更')
        with store.session() as conn:
            for params in updates:
                cursor = conn.execute('''UPDATE tasks SET result = ?
                    WHERE id = ? AND status = 'completed' AND result IS ?''', params)
                if cursor.rowcount != 1:
                    raise RuntimeError('更新完整性基线时任务已发生变化')
    return None
