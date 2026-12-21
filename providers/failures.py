"""Only finite, non-secret diagnostics may cross a provider boundary. No SDK imports."""
import re
import time
from collections.abc import Mapping
from email.utils import parsedate_to_datetime


WAIT_REASONS = {'provider_quota': 'quota', 'provider_balance': 'quota', 'provider_rate': 'rate'}
MAX_WAIT = 31 * 86400
import subprocess


MESSAGES = {
    'provider': '模型调用未成功，未记录具体原因',
    'provider_auth': '认证失败，请检查登录状态或 API 密钥',
    'provider_denied': '访问被拒绝，请检查账户权限或工作区策略',
    'provider_balance': '可用余额或点数不足，请检查计费账户',
    'provider_quota': '已达到使用额度上限，请查看配额或重置时间',
    'provider_rate': '请求被限流，请稍后再试',
    'provider_timeout': '模型请求超时，请检查网络或服务状态',
    'provider_plan_timeout': '已达到本地规划时限，未取得完整方案，未自动重试',
    'provider_plan_limit': '规划输出超过本地安全上限，未保存不完整方案',
    'provider_network': '无法连接模型服务，请检查网络、代理或证书',
    'provider_unavailable': '模型服务暂不可用，请稍后再试',
    'provider_model': '当前入口不支持或找不到该型号，请检查模型目录',
    'provider_request': '模型请求被拒绝，请检查输入长度或参数',
    'provider_empty': '模型未返回有效文本，请检查供应商状态',
    'provider_client': 'Codex 客户端不可用，请检查安装路径和执行权限',
}
NAMES = {'codex': 'Codex', 'openrouter': 'OpenRouter', 'unknown': ''}


def _status(value):
    if isinstance(value, str) and re.fullmatch('[45][0-9]{2}', value):
        value = int(value)
    return value if type(value) is int and 400 <= value <= 599 else 0


class ProviderFailure(RuntimeError):
    def __init__(self, code='provider', provider='unknown', status=0, *, retry_after=0):
        self.code = code if code in MESSAGES else 'provider'
        self.provider = provider if provider in NAMES else 'unknown'
        self.status = _status(status)
        # Keep only bounded numeric metadata locally, never headers or response text.
        self.retry_after = (retry_after if type(retry_after) is int and
                            0 < retry_after <= MAX_WAIT and self.code in WAIT_REASONS else 0)
        parts = [NAMES[self.provider], f'HTTP {self.status}' if self.status else '', MESSAGES[self.code]]
        super().__init__(' · '.join(part for part in parts if part))

    def marker(self):
        return f'gen:{self.code}:0:0:{self.provider}:{self.status}'

    def issue(self):
        data = {'code': self.code, 'message': str(self), 'line': 0, 'column': 0}
        if self.provider != 'unknown':
            data['provider'] = self.provider
        if self.status:
            data['http_status'] = self.status
        return data


def stored_issue(text):
    # Old gen:provider:0:0 records have no evidence for a more specific diagnosis.
    match = re.fullmatch(r'gen:(provider[a-z_]{0,22}):0:0(?::(openrouter|codex|unknown):(0|[45][0-9]{2}))?', text)
    if match and match[1] in MESSAGES:
        return ProviderFailure(match[1], match[2] or 'unknown', match[3]).issue()
    return None


_CODES = {
    'invalid_api_key': 'auth', 'authentication_error': 'auth', 'token_expired': 'auth',
    'access_denied': 'denied', 'permission_denied': 'denied', 'forbidden': 'denied',
    'insufficient_credits': 'balance', 'insufficient_balance': 'balance', 'payment_required': 'balance',
    'insufficient_quota': 'quota', 'usage_limit_reached': 'quota', 'quota_exceeded': 'quota',
    'usage_limit_exceeded': 'quota', 'billing_hard_limit_reached': 'quota',
    'usage_not_included': 'quota', 'usage_limit': 'quota', 'quota_exhausted': 'quota', 'context_window_exceeded': 'request',
    'unauthorized': 'auth', 'server_overloaded': 'unavailable',
    'rate_limit_exceeded': 'rate', 'rate_limit_error': 'rate', 'rate_limited': 'rate',
    'model_not_found': 'model', 'unsupported_model': 'model', 'model_not_supported': 'model',
    'context_length_exceeded': 'request', 'server_error': 'unavailable', 'timeout': 'timeout',
}
_HTTP = {400: 'request', 401: 'auth', 402: 'balance', 403: 'denied', 408: 'timeout',
         413: 'request', 422: 'request', 429: 'rate', 504: 'timeout'}


def _classify(provider, status, codes, hint='', default=None):
    # Inspect known error fields locally. Never put text, headers or exception repr in the result.
    normalized = (re.sub(r'(?<=[a-z])(?=[A-Z])', '_', value).lower()
                  for value in codes if isinstance(value, str) and len(value) <= 80)
    code = next((_CODES[c] for c in normalized if c in _CODES), None)
    text = hint[:2048].lower() if isinstance(hint, str) else ''
    if code in (None, 'rate') and status in (0, 400, 402, 403, 404, 429):
        if re.search(r'insufficient (?:balance|credits)|not enough credits|out of credits', text):
            code = 'balance'
        elif re.search(r'usage limit (?:has been )?(?:reached|exceeded)|hit your usage limit|exceeded your current quota|insufficient[_ ]quota|quota (?:exceeded|exhausted)', text):
            code = 'quota'
        elif not code and re.search(r'model.{0,100}(?:not supported|does not exist|not found|not available)|unsupported model', text):
            code = 'model'
    if not status and not code:
        if re.search(r'not logged in|please (?:log|sign) in|unauthorized|invalid api key|authentication failed', text):
            code = 'auth'
        elif re.search(r'rate limit|too many requests', text):
            code = 'rate'
        elif re.search(r'timed out|request timeout|deadline exceeded', text):
            code = 'timeout'
        elif re.search(r'connection (?:reset|refused|closed)|stream disconnected|error sending request|name resolution|dns error|network is unreachable', text):
            code = 'network'
    code = code or _HTTP.get(status) or ('unavailable' if status >= 500 else default)
    # Never grant an unattended retry to an authentication or permission failure,
    # even when the payload contains a contradictory quota/rate error.
    if status in (401, 403) or default in ('auth', 'denied'):
        code = _HTTP[status] if status in (401, 403) else default
    return ProviderFailure('provider_' + code if code else 'provider', provider, status)


def _timing(failure, fields, headers=None):
    """Keep only bounded durations from structured transport errors, never account data."""
    if failure.code not in WAIT_REASONS:
        return failure
    now = int(time.time())
    delays = []

    def add(value, absolute=False):
        if isinstance(value, str) and re.fullmatch(r'[0-9]{1,13}', value):
            value = int(value)
        if type(value) is not int:
            return
        if absolute:
            if value >= 10**12:
                value = (value + 999) // 1000
            value -= now
        if 0 < value <= MAX_WAIT:
            delays.append(value)

    for data in fields:
        for key in ('retry_after', 'retryAfter', 'retry_after_seconds', 'resets_in_seconds', 'reset_after_seconds'):
            add(data.get(key))
        for key in ('reset_at', 'resets_at', 'resetAt', 'resetsAt', 'retry_at'):
            add(data.get(key), True)
    if isinstance(headers, Mapping):
        value = headers.get('retry-after', headers.get('Retry-After'))
        add(value)
        if isinstance(value, str) and ',' in value and len(value) <= 64:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is not None:
                    add(int(date.timestamp()), True)
            except (ValueError, TypeError, OverflowError, OSError):
                pass
        add(headers.get('x-ratelimit-reset', headers.get('X-RateLimit-Reset')), True)
    if delays:
        failure.retry_after = max(delays)
    return failure


def from_exception(exc, provider='unknown'):
    if isinstance(exc, ProviderFailure):
        return exc
    body = getattr(exc, 'body', None)
    body = body if isinstance(body, dict) else {}
    error = body.get('error')
    if not isinstance(error, dict):
        error = body
    status = (_status(getattr(exc, 'status_code', 0)) or
              _status(getattr(getattr(exc, 'response', None), 'status_code', 0)) or
              _status(error.get('code')))
    codes = [getattr(exc, 'code', None), error.get('code'), error.get('type')]
    names = {cls.__name__ for cls in type(exc).__mro__}
    default = None
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or names & {'APITimeoutError', 'TimeoutException', 'ReadTimeout', 'ConnectTimeout'}:
        default = 'timeout'
    elif provider == 'codex' and isinstance(exc, (FileNotFoundError, PermissionError)):
        default = 'client'
    elif isinstance(exc, ConnectionError) or names & {'APIConnectionError', 'NetworkError', 'ConnectError', 'ProxyError', 'RemoteProtocolError'}:
        default = 'network'
    elif 'AuthenticationError' in names:
        default = 'auth'
    elif 'RateLimitError' in names:
        default = 'rate'
    elif 'PermissionDeniedError' in names:
        default = 'denied'
    failure = _classify(provider, status, codes, error.get('message', ''), default)
    return _timing(failure, (error, body), getattr(getattr(exc, 'response', None), 'headers', None))


def codex_failure(event, stderr=''):
    # CLI stream errors may include a credential, input, or response URL. Only inspect error events.
    error = event.get('error') or event
    if not isinstance(error, dict):
        error = {'message': error}
    msg = error.get('message')
    hint = msg[:1500] if isinstance(msg, str) else ''
    info = error.get('codex_error_info') or error.get('codexErrorInfo')
    codes = [error.get('code'), error.get('type'), info]
    fields = [error]
    if isinstance(info, dict):
        codes.extend(info.keys())
        fields.extend([info, *(value for value in info.values() if isinstance(value, dict))])
    status = next((v for field in fields for key in ('http_status_code', 'httpStatusCode',
                   'status_code', 'http_status', 'code') if (v := _status(field.get(key)))), 0)
    codes.extend(field.get(key) for field in fields[1:] for key in ('code', 'type'))
    for text in (hint, stderr[-2048:] if isinstance(stderr, str) else ''):
        match = re.search(r'\b(?:HTTP(?:/[0-9.]+)?|(?:unexpected )?status(?: code)?)[: =]+([45][0-9]{2})\b', text, re.I)
        result = _classify('codex', status or (_status(match[1]) if match else 0), codes, text)
        if result.code != 'provider' or result.status:
            return _timing(result, fields)
    return ProviderFailure(provider='codex')
