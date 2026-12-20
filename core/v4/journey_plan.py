"""Compile declarative per-case steps to the existing isolated journey runner (never execute here)."""
import re
from pathlib import PurePosixPath

from core.v4.journey_service import CHANNELS, MODES
from core.v4.project_detector import layout
from core.v4.receipts import canonical

INSTRUCTIONS = '''
自动规划联调：只写下述数据，不直接提供 verification_suite、命令、脚本、外部URL、密钥、个人或正式数据。按项目真实技术栈选用，不改变业务，不添加专供测试的伪按钮。
1) 凡有真实网页模块（含静态网页、Vue、Flutter Web），每个模块至少一个场景中附 browser 对象，示意：{"module":"frontend/web","path":"index.html","steps":[{"action":"fill","selector":"#qty","value":"2"},{"action":"click","selector":"#save"},{"action":"text","selector":"#total","value":"2"}],"requests":[{"key":"POST /api/cart","body":{"qty":2}}]}。使用本项目实际路径和稳定选择器，每个场景必须点击并以可见文本断言结束；requests 逐次列出所有请求（重复提交要重复列出），纯页面省略 requests。收集浏览器证据之外也要有独立可执行测试。小程序、原生 App、设备另列终端检查，不能用网页替代。
2) 本地 Python API/数据库联调（FastAPI、backend/scripts/bootstrap.py 或有接口的 Python 服务）在方案顶层提供 service_plan，例如 {"driver":"asgi","entry":"backend.app.main:app","bootstrap":["backend.scripts.bootstrap"],"health":"/health","tables":{"cart":1},"simulate":{}}。标准库 HTTP 服务可用 driver=module 和 entry=backend.server；只引用本计划中的 backend 模块。用新建隔离 SQLite 和合成数据；tables 是重启后真实业务表的行数。只对实际使用的仿真服务给出通道及模式。明确无数据库的无状态服务必须声明顶层 database=null，service_plan 中 storage="none"，省略 tables 和 bootstrap，仍需接口与重启断言。
3) 有 service_plan 时在对应场景提供 api_checks 和 after_restart 两组数组（项目合计均非空），每项形如 {"key":"GET /api/cart","status":200,"expected":{"qty":2}}。先执行 api_checks，再依次操作网页，最后重启临时服务并检查 after_restart。GET 无 body，POST 明确合成对象 body。前后端组合至少一个 browser.requests 真实命中对应本地 /api/ 路径，不能用固定响应替代。非 Python 后端不能伪称该驱动支持，使用独立对应技术栈测试并明确未支持的联调边界。CLI 不虚构网页或服务。
'''


class InvalidJourney(ValueError):
    def __init__(self, message, case=None):
        self.message, self.cases = message, [case] if case else []
        super().__init__(message)


def _need(ok, message, case=None):
    if not ok:
        raise InvalidJourney(message, case)


# Strict subset of the browser probe grammar. No script evaluation and no arbitrary selectors.
_PATH = re.compile(r'[a-zA-Z0-9_@-][a-zA-Z0-9_@.-]{0,95}(?:/[a-zA-Z0-9_@-][a-zA-Z0-9_@.-]{0,95})*')
_ATOM = re.compile(r'''(?:[A-Za-z][a-zA-Z0-9_-]*)?(?:[.#][a-zA-Z_][a-zA-Z0-9_-]*|\[(?:data-[a-zA-Z0-9_-]+|name|type|id|role|aria-label)(?:=(?:"[\w-]+"|'[\w-]+'|[a-zA-Z_][a-zA-Z0-9_-]*))?\])*''')
_PRIVATE = re.compile(r'(?i)password|passwd|credential|private[ _-]?key|authorization|cookie|secret|api[ _-]?key|access[ _-]?token|^token$|^__proto__$|^prototype$|^constructor$')


def _string(value, limit):
    return (isinstance(value, str) and len(value.encode('utf-16-le')) <= limit * 2
            and not re.search(r'[\x00-\x1f\x7f]|(?i:https?://|file:|bearer |-----BEGIN |javascript:)', value))


def _synthetic(value, depth=0):
    if depth > 10:
        return False
    if isinstance(value, dict):
        return all(_string(k, 96) and not _PRIVATE.search(k) and _synthetic(v, depth+1) for k,v in value.items())
    if isinstance(value, list):
        return all(_synthetic(x, depth+1) for x in value)
    if isinstance(value, str):
        return _string(value, 1024)
    return value is None or isinstance(value, bool) or (type(value) in (int, float) and abs(value) < 2**53)


def _path(value):
    return _string(value, 240) and '..' not in value and _PATH.fullmatch(value)


def _request(item, case, *, assertion):
    message = '接口须是本地 GET/POST 路径，仅允许受控合成请求体，断言须含非空预期。'
    fields = {'key', 'body', 'expected', 'status'} if assertion else {'key', 'body'}
    _need(isinstance(item, dict) and item.keys() <= fields and _synthetic(item), message, case)
    key = item.get('key')
    _need(isinstance(key, str) and '@' not in key and key.startswith(('GET /', 'POST /'))
          and _path(key.split('/',1)[1]), message, case)
    if key.startswith('POST '):
        _need(isinstance(item.get('body'), dict) and len(canonical(item['body'])) <= 32768, message, case)
    else:
        _need('body' not in item, message, case)
    if assertion:
        status = item.get('status', 200)
        _need(isinstance(item.get('expected'), dict) and item['expected'] and type(status) is int
              and (200 <= status < 300 or 400 <= status <= 599), message, case)
    else:
        _need(key.partition(' ')[2].startswith('/api/'), '浏览器实时接口仅限 /api/。', case)
    return key


def _browser(case, sites, files):
    key, spec = case['id'], case['browser']
    _need(isinstance(spec, dict) and spec.keys() <= {'module','path','steps','requests','viewport'}
          and spec.get('module') in sites, '浏览器场景须指向计划内的网页构建模块。', key)
    module, path, steps = spec['module'], spec.get('path'), spec.get('steps')
    _need(any(name.startswith(module + '/') for name in case['implementation_files']),
          '网页场景必须包含该模块的实现文件和责任任务。', key)
    _need(_path(path) and path.endswith('.html') and not path.startswith('api/')
          and (sites[module] != 'static_web' or (PurePosixPath(module)/path).as_posix() in files),
          '缺少对应的本地 HTML 入口。', key)
    _need(isinstance(steps, list) and 2 <= len(steps) <= 16, '请提供点击与可见文本断言。', key)
    for step in steps:
        _need(isinstance(step, dict) and step.get('action') in ('click','fill','text'), '仅支持 click、fill、text。', key)
        selector, action = step.get('selector'), step['action']
        _need(_string(selector, 160) and not _PRIVATE.search(selector) and len(selector.split(' ')) <= 6
              and all(atom and _ATOM.fullmatch(atom) for atom in selector.split(' ')), '请使用简短安全的元素选择器。', key)
        fields = {'action', 'selector'}
        if action != 'click':
            fields.add('value')
            _need(_string(step.get('value'), 512) and (action != 'text' or step['value'].strip()), '缺少输入或预期文本。', key)
        _need(set(step) == fields, '操作步骤包含不支持的字段。', key)
    _need(any(x['action'] == 'click' for x in steps) and steps[-1]['action'] == 'text', '必须真实点击且以文本断言结束。', key)
    scenario = dict(id=key, path=path, steps=steps)
    if 'viewport' in spec:
        v = spec['viewport']
        _need(isinstance(v, dict) and set(v) == {'width','height'} and all(type(x) is int for x in v.values())
              and 320 <= v['width'] <= 1440 and 240 <= v['height'] <= 1080, '视口尺寸不支持。', key)
        scenario['viewport'] = v
    # Separate allowlists per case, even if several pages use the same endpoint.
    group = dict(module=module, scenarios=[scenario], live=[], bodies={}, counts={})
    requests = spec.get('requests', [])
    _need(isinstance(requests, list) and len(requests) <= 32, '每个页面最多安排 32 个请求。', key)
    for req in requests:
        route = _request(req, key, assertion=False)
        group['counts'][route] = group['counts'].get(route, 0) + 1
        if route not in group['live']:
            group['live'].append(route)
        if route.startswith('POST '):
            group['bodies'].setdefault(route, []).append(req['body'])
    return group


def _service(config, files, *, stateless_allowed):
    _need(isinstance(config, dict) and config.keys() <= {'entry','driver','bootstrap','health','tables','simulate','storage'},
          '请规划后端模块、初始化入口和 SQLite 真实表断言，不得嵌入可执行命令。')
    driver = config.get('driver', 'asgi')
    init = config.get('bootstrap', [])
    _need(driver in ('module', 'asgi') and isinstance(init, list) and len(init) <= 3, '服务启动方式或初始化模块无效。')
    for i, name in enumerate([config.get('entry'), *init]):
        suffix = r':[a-zA-Z_]\w*' if not i and driver == 'asgi' else ''
        _need(isinstance(name, str) and re.fullmatch(r'backend(?:\.[a-zA-Z_]\w*)+' + suffix, name, re.ASCII)
              and name.partition(':')[0].replace('.', '/') + '.py' in files, '服务或初始化入口必须是已分配的后端模块。')
    health, tables, sim = config.get('health','/health'), config.get('tables'), config.get('simulate', {})
    _need(isinstance(health, str) and health.startswith('/') and '@' not in health and _path(health[1:]), '健康检查仅限本地路径。')
    stateless = config.get('storage') == 'none'
    if stateless:
        _need(stateless_allowed and not init and 'tables' not in config,
              '只有明确无数据库且无初始化脚本的服务可声明无存储。')
    else:
        _need('storage' not in config, '仅支持隔离 SQLite 或明确无存储的服务。')
    _need(stateless or isinstance(tables, dict) and 1 <= len(tables) <= 64 and all(re.fullmatch(r'[a-zA-Z_]\w{0,63}', k, re.ASCII)
          and type(v) is int and 0 <= v <= 10000000 for k,v in tables.items()), '必须指定 SQLite 表及重启后的预期行数。')
    _need(isinstance(sim, dict) and all(k in CHANNELS and v in MODES for k,v in sim.items()), '只允许内置仿真通道及模式。')
    return dict(config, checks=[], after_restart=[])


def compile_suite(plan):
    files = {p for t in plan['tasks'] for p in t['deliverables']}
    modules = layout({PurePosixPath(f) for f in files})
    sites = {m['relative_path']:m['language'] for m in modules if m['language'] == 'static_web'
             or m['kind'] == 'flutter_web' or (m['language'] == 'nodejs' and m['relative_path'].startswith('frontend/')
             and (m['relative_path'] in {'frontend/web', 'frontend/h5', 'frontend/admin'} or
                  any(p.startswith(m['relative_path'] + '/') and p.endswith('.html') for p in files)))}
    web_targets = {'web', 'h5', 'admin'}
    declared = {str(x).lower() for x in plan.get('targets') or []} & web_targets
    _need(all(any(s == 'frontend/'+target or s.startswith('frontend/'+target+'/') for s in sites)
              or any(lang == 'flutter' for lang in sites.values()) and target == 'web' for target in declared),
          '已声明的网页端缺少相应的构建模块或 HTML 入口。')
    needs_browser = bool(sites) or any(PurePosixPath(f).name.startswith('playwright.config.') or
                                        f.startswith('tests/frontend/') and 'browser' in f for f in files)
    python = any(p.startswith('backend/') and p.endswith('.py') for p in files)
    api_stack = str(plan.get('backend', '')).lower()
    has_backend = any(t['role'] == 'backend' for t in plan['tasks'])
    needs_service = (any(tag in api_stack for tag in ('fastapi', 'flask', 'django', 'httpserver', 'asgi'))
                     or 'backend/scripts/bootstrap.py' in files or (python and bool(plan.get('api_contract')))
                     or (sites and has_backend))
    _need(not needs_service or python, '当前联调驱动需要受支持的 Python 服务，其他技术栈不可用网页或合同测试冒充联调。')
    service = None
    if 'service_plan' in plan:
        stateless = ('database' in plan and plan['database'] is None and 'backend/scripts/bootstrap.py' not in files
                     and not any(name.startswith('backend/') and name.endswith('.sql') for name in files))
        service = _service(plan['service_plan'], files, stateless_allowed=stateless)
    _need(not needs_service or service, '缺少 service_plan：须规划本地接口、初始化和恢复后表断言。')
    groups = []
    for case in plan['acceptance_plan']['cases']:
        if 'browser' in case:
            group = _browser(case, sites, files)
            _need(not group['live'] or service, '浏览器实时请求缺少本地后端。', case['id'])
            _need(not group['live'] or any(p.startswith('backend/') for p in case['implementation_files']),
                  '实时联调须关联对应的前端和后端实现。', case['id'])
            groups.append(group)
        for source, dest in (('api_checks','checks'), ('after_restart','after_restart')):
            if source in case:
                items = case[source]
                _need(service and isinstance(items, list) and 0 < len(items) <= 40, '接口断言必须关联本地服务和场景。', case['id'])
                for item in items:
                    _need(any(p.startswith('backend/') for p in case['implementation_files']),
                          '接口场景须关联后端实现文件。', case['id'])
                    _request(item, case['id'], assertion=True)
                    service[dest].append(dict(item, case_id=case['id']))
    _need(not needs_browser or (groups and {g['module'] for g in groups} == set(sites)), '每个计划网页模块都需要点击和结果断言。')
    _need(len(groups) <= 12, '浏览器用例超过当前隔离执行容量，请拆分验收范围后复核。')
    if service:
        _need(all(0 < len(service[k]) <= 40 for k in ('checks','after_restart')), '服务须同时规划重启前及恢复后的 API 断言。')
        _need(not groups or any(g['live'] for g in groups), '网页与后端必须至少有一次受控真实联调请求。')
    spec = {}
    if service:
        spec['service'] = service
    if groups:
        spec['browsers'] = groups
    _need(len(canonical(spec)) <= 256 * 1024, '联调配置超过 256 KiB。')
    return spec or None
