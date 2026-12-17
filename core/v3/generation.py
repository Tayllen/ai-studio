"""Bounded, deterministic recovery of model envelopes. Never evaluate a response."""
import json
import re

from providers.failures import MESSAGES as PROVIDER_MESSAGES, stored_issue


MESSAGES = {
    'json': '模型返回的 JSON 格式错误',
    'duplicate_key': '模型返回的 JSON 含重复字段',
    'shape': '返回格式不符：需要 files 数组及 path、content 字符串',
    'missing': '未返回全部已分配文件',
    'empty': '生成了不允许为空的文件',
    'unsafe_template': '配置模板 .env.example 必须逐行使用 KEY= 空值声明，不得包含值、注释或重复项',
    'python': '生成的 Python 代码语法错误',
    'escapes': 'Python 换行或反斜杠转义异常',
    'file_json': '生成的 JSON 文件格式错误',
    'encoding': '生成内容不是有效的 UTF-8 文本',
    'size': '模型输出超出大小限制',
    'scope': '交付路径或文件归属校验未通过',
    'conflict': '目标已存在或发生变更，未覆盖',
    'provider': PROVIDER_MESSAGES['provider'],
    'blocked': '等待失败的上游任务恢复',
    'unknown': '节点执行失败，请查看本机任务日志',
}
RETRYABLE = frozenset({'json', 'shape', 'missing', 'empty', 'python', 'escapes', 'file_json', 'encoding'})


class GenerationError(ValueError):
    def __init__(self, code, line=0, column=0):
        self.code = code
        self.line = line or 0
        self.column = column or 0
        super().__init__(MESSAGES[code])

    def marker(self):
        return f'gen:{self.code}:{self.line}:{self.column}'

    def correction(self):
        position = f'（第 {self.line} 行，第 {self.column} 列）' if self.line else ''
        return ('\n上次输出未通过校验：' + MESSAGES[self.code] + position + '。只重新输出本任务的完整 JSON。'
                '不得省略已分配文件，不得新增文件。content 使用一层标准 JSON 转义，不要把整个源码重复编码。'
                'Python 文件须能编译，只有 __init__.py 可使用空字符串。')


def public_issue(error):
    """Translate only known codes/legacy patterns. Never return raw exception text."""
    text = error[:512] if isinstance(error, str) else ''
    provider = stored_issue(text)
    if provider:
        return provider
    key, line, column = 'unknown', 0, 0
    marker = re.fullmatch(r'gen:([a-z_]{1,24}):(\d{1,7}):(\d{1,7})', text)
    legacy = re.search(r': line (\d{1,7}) column (\d{1,7}) \(char \d+\)$', text)
    if marker and marker[1] in MESSAGES:
        key, line, column = marker[1], int(marker[2]), int(marker[3])
    elif legacy:
        key, line, column = 'json', int(legacy[1]), int(legacy[2])
    elif 'unexpected character after line continuation character' in text:
        key = 'escapes'
        loc = re.search(r'line (\d{1,7})\)', text)
        line = int(loc[1]) if loc else 0
    elif text.startswith(('文件内容为空', '空文件')):
        key = 'empty'
    elif text.startswith(('目标文件已存在', '生成期间交付文件', '交付内容写入后')):
        key = 'conflict'
    elif text.startswith('依赖任务未完成'):
        key = 'blocked'
    return {'code': key, 'message': MESSAGES[key], 'line': line, 'column': column}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise GenerationError('duplicate_key')
        result[key] = value
    return result


def _invalid_number(_value):
    raise GenerationError('json')


def parse_envelope(raw, fixes):
    if not isinstance(raw, str):
        raise GenerationError('shape')
    if len(raw) > 4_000_000:
        raise GenerationError('size')
    text = raw.strip().removeprefix('\ufeff').strip()
    if text.startswith('```'):
        lines = text.split('\n')
        if lines[0].strip().lower() in ('```json', '```') and lines[-1].strip() == '```':
            text = '\n'.join(lines[1:-1])
    # Only fix delimiters pointed to by the strict parser, never search/replace inside values.
    for attempt in range(5):
        try:
            data = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_number)
            break
        except json.JSONDecodeError as exc:
            end = exc.pos
            prefix = text[:end].rstrip(' \t\r\n')
            closer = text[end:end + 1]
            reason = None
            if closer in ('}', ']') and prefix.endswith(',') and exc.msg in (
                    'Expecting property name enclosed in double quotes', 'Expecting value',
                    'Illegal trailing comma before end of object', 'Illegal trailing comma before end of array'):
                start, reason = len(prefix) - 1, 'trailing_comma'
            elif exc.msg == "Expecting ':' delimiter" and closer == '}':
                # A dangling whitespace-only key without a colon/value (observed T7).
                match = re.search(r',[ \t\r\n]*"[ \t]*"\Z', prefix)
                if match:
                    start, reason = match.start(), 'blank_key_fragment'
            elif text[end:end+1] == ',' and exc.msg.startswith('Illegal trailing comma before end of '):
                start, end, reason = end, end + 1, 'trailing_comma'
            if not reason or attempt == 4:
                raise GenerationError('json', exc.lineno, exc.colno) from None
            text = text[:start] + text[end:]
            fixes.append(reason)
        except GenerationError:
            raise
        except (ValueError, RecursionError):
            raise GenerationError('json') from None
    if not isinstance(data, dict) or not isinstance(data.get('files'), list):
        raise GenerationError('shape')
    return data


def checked_python(content, filename, fixes):
    try:
        compile(content, filename, 'exec', dont_inherit=True)
        return content
    except SyntaxError as exc:
        escape_error = exc.msg == 'unexpected character after line continuation character'
        issue = GenerationError('escapes' if escape_error else 'python', exc.lineno, exc.offset)
    except (ValueError, OverflowError, RecursionError):
        raise GenerationError('python') from None
    # A valid source is never decoded. Require the physical one-line, double-encoded
    # shape, an actual escaped line break at the failure, and a lossless round trip.
    if (not escape_error or '\n' in content or '\r' in content or content.count(r'\n') < 2
            or content[issue.column - 2:issue.column] != r'\n'):
        raise issue
    try:
        decoded = json.loads('"' + content + '"')
        if json.dumps(decoded, ensure_ascii=False)[1:-1] != content or decoded.count('\n') < 2:
            raise issue
        if any(ord(c) < 32 and c not in '\n\t\r' for c in decoded):
            raise issue
        compile(decoded, filename, 'exec', dont_inherit=True)
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        raise issue from None
    fixes.append('python_escapes')
    return decoded
