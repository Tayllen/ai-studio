"""Server-owned design policy and the immutable input consumed by V4 tasks."""
import hashlib
import json
from pathlib import Path

APPROVED_FILE = 'docs/approved_design.json'
_VISUAL = {'app', 'web', 'h5', 'admin', 'android', 'ios', 'desktop', 'mobile',
           'miniapp', 'miniprogram', 'mini_program', '小程序', '网页', '管理后台'}
_EMPTY = {'', '-', 'none', 'null', 'n/a', 'false', '无', '不需要', '不适用', '无前端'}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=True, allow_nan=False)


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _configured(value):
    """An empty stack template is not evidence of a UI (e.g. CLI plans)."""
    if isinstance(value, dict):
        return any(_configured(v) for v in value.values())
    if isinstance(value, list):
        return any(_configured(v) for v in value)
    if isinstance(value, str):
        return value.strip().lower() not in _EMPTY
    return bool(value)


def tag_plan(plan):
    """Only when saving a *new Dashboard plan*; never migrate existing approvals."""
    plan = dict(plan)
    plan.pop('design_review', None)  # Not an LLM-controlled approval or opt-out.
    targets = plan.get('targets')
    if isinstance(targets, dict):
        targets = [name for name, stack in targets.items() if _configured(stack)]
    elif not isinstance(targets, list):
        targets = [targets]
    if (_configured(plan.get('frontend')) or any(str(t).strip().lower() in _VISUAL for t in targets)
            or any(t.get('role') == 'designer' or str(t.get('role')).startswith('frontend_')
                   or any(str(p).startswith(('design/', 'frontend/')) for p in t.get('deliverables', []))
                   for t in plan.get('tasks', []))):
        plan['design_review'] = {'enabled': True}
    return plan


def approved_record(version, sha256, document):
    text = encode({'version': version, 'sha256': sha256, 'document': document})
    return {'enabled': True, 'version': version, 'sha256': sha256, 'file_sha256': digest(text)}, text


def load_approved(root, plan):
    """Verify every time the reference is consumed, including a resumed workflow."""
    review = plan.get('design_review')
    if not review:
        return None
    path = Path(root).resolve() / APPROVED_FILE
    if (review.get('enabled') is not True or not review.get('file_sha256')
            or path.resolve() != path or not path.is_file() or path.stat().st_size > 100 * 1024):
        raise ValueError('缺少已审批设计依据')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != review['file_sha256']:
        raise ValueError('已审批设计文件发生变化')
    record = json.loads(raw)
    if (record['version'], record['sha256']) != (review['version'], review['sha256']):
        raise ValueError('设计版本不匹配')
    if isinstance(record['document'], dict) and 'codec' in record['document']:
        from core.v4.design_document import expand_design
        return expand_design(record['document'])
    return record['document']
