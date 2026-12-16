"""Static, offline design documents. Only emit markup rebuilt from the allowlists."""
import base64
import json
import re
import string
import zlib
from collections import Counter
from itertools import product
from html import escape, unescape
from html.parser import HTMLParser

from core.v4.design_review import encode


_LIMIT = 80 * 1024
_SHARED_STYLE = 48 * 1024
_EXPANDED = _LIMIT + _SHARED_STYLE
_CODEC = 'zlib-json-v1'
_ID = re.compile(r'[a-z][a-z0-9_-]{0,31}')
_VOID = {'br', 'hr', 'wbr'}
_TAGS = _VOID | set("""
main header footer nav section article aside div span h1 h2 h3 h4 h5 h6 p strong b em i u s
small mark code pre kbd samp sup sub time blockquote cite address abbr figure figcaption
ul ol li dl dt dd table caption thead tbody tfoot tr td th a button details summary
""".split())
_PROPS = set("""
color background background-color background-image background-position background-size background-repeat
background-clip opacity box-sizing box-shadow display visibility position top right bottom left inset
z-index overflow overflow-x overflow-y float clear isolation aspect-ratio width min-width max-width
height min-height max-height margin padding gap row-gap column-gap flex flex-grow flex-shrink flex-basis
flex-direction flex-wrap flex-flow order align-content align-items align-self justify-content justify-items
justify-self place-items place-content place-self grid grid-template grid-template-columns grid-template-rows
grid-template-areas grid-area grid-column grid-column-start grid-column-end grid-row grid-row-start
grid-row-end grid-auto-flow grid-auto-rows grid-auto-columns grid-gap grid-column-gap grid-row-gap
border border-radius border-width border-style border-color border-collapse border-spacing table-layout
outline outline-width outline-color outline-style outline-offset font font-family font-size font-weight
font-style font-variant line-height letter-spacing word-spacing white-space word-break overflow-wrap
text-align text-indent text-decoration text-transform text-shadow text-overflow vertical-align
list-style-type list-style-position transform transform-origin transition transition-property
transition-duration transition-timing-function cursor user-select content filter backdrop-filter
""".split())
for _side in ('top', 'right', 'bottom', 'left'):
    _PROPS.update(f'{key}-{_side}' for key in ('margin', 'padding', 'border'))
    _PROPS.update(f'border-{_side}-{key}' for key in ('width', 'style', 'color'))
for _edge in ('top-left', 'top-right', 'bottom-left', 'bottom-right'):
    _PROPS.add(f'border-{_edge}-radius')
_FUNCTIONS = set("""
rgb rgba hsl hsla hwb oklch oklab color-mix linear-gradient radial-gradient conic-gradient
repeating-linear-gradient repeating-radial-gradient min max clamp calc var repeat minmax fit-content
translate translatex translatey translate3d rotate scale scalex scaley skew skewx skewy cubic-bezier
blur brightness contrast grayscale saturate drop-shadow
""".split())
_MEDIA = re.compile(r'(?:screen\s+and\s+)?\(\s*(?:(?:max|min)-width\s*:\s*[0-9]{1,4}(?:px|em|rem)'
                    r'|orientation\s*:\s*(?:portrait|landscape)|prefers-color-scheme\s*:\s*(?:dark|light))\s*\)')
_SELECTOR = re.compile(
    r'([a-z][a-z0-9]*|\*|:root)?'
    r'((?:\.[a-zA-Z_][a-zA-Z0-9_-]*|:(?:hover|focus-visible|focus-within|focus|active|disabled|'
    r'first-child|last-child|only-child|nth-child\((?:even|odd|[0-9]{1,4})\))|::(?:before|after))*)')
_TOKEN = re.compile(r'''([a-zA-Z0-9_-]+)\(|[a-zA-Z0-9_-]+|"[^"\r\n]*"|'[^'\r\n]*'|[\s.,#%+/)*]''')

DESIGN_FORMAT = """只输出一个 JSON 对象，不能有 Markdown 或其他字段。例如：
{"summary":"移动端日程","css":":root{--brand:#2563eb}.card{display:grid;gap:12px;padding:24px;background:linear-gradient(135deg,#eff6ff,#fff)}a{color:var(--brand)}@media (max-width:640px){.card{padding:12px}}","screens":[{"id":"home","title":"日程","html":"<main class='card'><h1>今天</h1><a href='#detail'>查看会议 →</a></main>"},{"id":"detail","title":"会议详情","html":"<section><h2>设计评审</h2><a href='#home'>返回</a></section>"}]}
紧凑 JSON UTF-8 ≤80 KiB（包括中文、转义和所有屏幕）。目标 64 KiB 以内，复用公共样式，使用简短类名，预留 HTML 属性规范化与转义空间，不省略指定页面。summary 非空≤2000字；css 字符串可为空；screens 1–16 项，每项仅 id、title、html。
只输出明文。先覆盖要求的代表屏，优先用屏内状态呈现分支，不任意扩屏。避免重复装饰和大段内联样式，不用 pointer-events。
id 唯一，匹配 [a-z][a-z0-9_-]{0,31}；title 非空≤100字；html 非空片段，按序闭合，深度≤40，每屏≤2048个标签。
只能用以下标签：""" + ' '.join(sorted(_TAGS)) + """
属性仅 class（英文类名）、title、aria-label、aria-hidden=true/false、style（同下文声明规则），
td/th 可用 colspan/rowspan 1–64；button 仅作装饰，可用 type=button；切页只能 a href="#已有页面id"，
不要嵌套交互元素。图标请用文字、Unicode 或 CSS。禁止脚本、资源、网址、表单、事件、id 和整页文档标签。
css 直接写样式表，不加 style 标签。选择器支持标签、.class、*、:root、body、空格、>、+、~、逗号、
:hover、:active、:focus、:focus-visible、:focus-within、:disabled、:first-child、:last-child、:only-child、
:nth-child(正整数/odd/even)、::before、::after。支持单层 @media (max-width:640px) 等 min/max-width(px/em/rem)、
orientation 和 prefers-color-scheme。可用 --英文变量名、色值、引号字体和中文内容。class 每个词匹配 [A-Za-z_][A-Za-z0-9_-]{0,79}，每属性≤64词，title/aria-label≤256字，style≤4096字；
每个声明值≤2048字，函数最多嵌套12层，每组≤32个选择器。禁止注释、反斜杠转义、!important、url 和其他 @规则。
属性：""" + ' '.join(sorted(_PROPS)) + '\n函数：' + ' '.join(sorted(_FUNCTIONS))


def _require(condition):
    if not condition:
        raise ValueError('设计文档格式无效或包含不支持的内容')


def _text(value, limit, *, empty=False):
    _require(type(value) is str and len(value) <= limit)
    _require(not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]', value))
    _require(empty or value.strip())
    return value.strip()


def _declarations(css):
    _require(not any(c in css for c in ('<', '\\', '{', '}', '/*', '*/', '@')))
    for item in css.split(';'):
        if not item.strip():
            continue
        key, _, value = item.partition(':')
        key, value = key.strip(), value.strip()
        _require(key in _PROPS or re.fullmatch(r'--[a-zA-Z_][\w-]{0,63}', key))
        _require(value and len(value) <= 2048)
        pos = depth = 0
        while pos < len(value):
            token = _TOKEN.match(value, pos)
            _require(token)
            if token[1]:
                _require(token[1].lower() in _FUNCTIONS and depth < 12)
                depth += 1
            elif token[0] == ')':
                depth -= 1
                _require(depth >= 0)
            pos = token.end()
        _require(depth == 0)


def _selector(raw):
    # Keep all selectors below the trusted page shell, including sibling combinators.
    parts = re.findall(r'[>+~]|[^\s>+~]+', raw)
    _require(0 < len(parts) <= 24)
    result = ['[data-page]']
    for index, part in enumerate(parts):
        if part in ('>', '+', '~'):
            _require(index and index + 1 < len(parts) and parts[index - 1] not in ('>', '+', '~'))
            result.append(part)
            continue
        match = _SELECTOR.fullmatch(part)
        _require(match)
        tag, suffix = match.groups()
        if tag in ('body', 'html', ':root'):
            _require(not index)
            tag = '[data-canvas]'
        else:
            _require(tag in _TAGS or tag in (None, '*'))
        result.append(('label' if tag == 'a' else tag or '') + suffix)
    return ' '.join(result)


def _stylesheet(css):
    _require(not any(c in css for c in ('<', '\\', '/*', '*/')))
    result, media, pos = [], False, 0
    for match in re.finditer(r'[{}]', css):
        if match.start() < pos:  # Closing brace already consumed by an ordinary rule.
            continue
        head = css[pos:match.start()].strip()
        pos = match.end()
        if match[0] == '}':
            _require(media and not head)
            result.append('}')
            media = False
        elif head.startswith('@media'):
            _require(not media and _MEDIA.fullmatch(head[6:].strip()))
            result.append(head + '{')
            media = True
        else:
            end = css.find('}', pos)
            _require(end >= pos and '{' not in css[pos:end])
            body = css[pos:end]
            _declarations(body)
            selectors = head.split(',')
            _require(len(selectors) <= 32)
            result.append(','.join(map(_selector, selectors)) + '{' + body + '}')
            pos = end + 1
    _require(not media and not css[pos:].strip())
    return ''.join(result)


class _Fragment(HTMLParser):
    def __init__(self, pages, render, map_class=None):
        super().__init__(convert_charrefs=False)
        self.pages, self.render = pages, render
        self.map_class = map_class
        self.stack, self.parts, self.count = [], [], 0

    def handle_starttag(self, tag, attrs):
        self.count += 1
        _require(tag in _TAGS and len(self.stack) < 40 and self.count <= 2048)
        _require(len(attrs) == len(dict(attrs)))
        if tag in ('a', 'button', 'details', 'summary'):
            _require('a' not in self.stack and 'button' not in self.stack)
        if tag == 'a':
            _require('href' in dict(attrs))
        pairs = []
        for key, value in attrs:
            _require(value is not None)
            if key == 'class':
                _require(0 < len(value.split()) <= 64 and all(
                    re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,79}', part) for part in value.split()))
                names = value.split()
                value = ' '.join(map(self.map_class, names) if self.map_class else names)
            elif key == 'href' and tag == 'a':
                _require(value.startswith('#') and value[1:] in self.pages)
                if self.render:
                    key, value = 'for', 'ds-' + value[1:]
            elif key in ('title', 'aria-label'):
                value = _text(value, 256)
            elif key == 'aria-hidden':
                _require(value in ('true', 'false'))
            elif key == 'style':
                value = _text(value, 4096)
                _declarations(value)
            elif tag == 'button' and key == 'type':
                _require(value == 'button')
            elif tag in ('th', 'td') and key in ('colspan', 'rowspan'):
                _require(re.fullmatch(r'[1-9][0-9]?', value) and int(value) <= 64)
            else:
                _require(False)
            pairs.append(f' {key}="{escape(value)}"')
        if tag not in _VOID:
            self.stack.append(tag)
        name = 'label' if self.render and tag == 'a' else tag
        self.parts.append('<' + name + ''.join(pairs) + '>')

    def handle_startendtag(self, tag, attrs):
        _require(tag in _VOID)
        self.handle_starttag(tag, attrs)

    def parse_endtag(self, i):
        # HTMLParser otherwise silently accepts junk attributes on end tags.
        _require(re.compile(r'</[A-Za-z0-9]+\s*>').match(self.rawdata, i))
        return super().parse_endtag(i)

    def handle_endtag(self, tag):
        _require(self.stack and self.stack.pop() == tag)
        self.parts.append('</label>' if self.render and tag == 'a' else f'</{tag}>')

    def handle_data(self, data):
        _require('<' not in data)
        self.parts.append(escape(data, quote=False))

    def handle_entityref(self, name):
        self.parts.append(escape(unescape('&' + name + ';'), quote=False))

    def handle_charref(self, name):
        _require(len(name) <= 10)
        self.handle_entityref('#' + name)

    def handle_comment(self, data):
        _require(False)

    handle_decl = handle_pi = unknown_decl = handle_comment

    def parse(self, source):
        try:
            self.feed(source)
            self.close()
        except (ValueError, AssertionError, OverflowError):
            raise ValueError('页面片段无效') from None
        _require(not self.stack)
        return ''.join(self.parts)


class DesignSizeError(ValueError):
    """Separate a size failure from content rejected by the allowlists."""


def _bytes(obj):
    return len(json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode())


def _size(obj):
    if _bytes(obj) > _LIMIT:
        raise DesignSizeError('原型超过 80 KiB')


def _budget(obj, layered):
    if not layered:
        return _size(obj)
    # Extra space is only for a shared stylesheet, never arbitrary page content.
    if (len(obj['screens']) < 2 or len(obj['css'].encode()) > _SHARED_STYLE
            or _bytes(obj) > _EXPANDED):
        raise DesignSizeError('多屏原型超出分区预算')
    _size(dict(obj, css=''))


def _validate_plain(obj: dict, *, layered=False) -> dict:
    _require(type(obj) is dict and obj.keys() == {'summary', 'css', 'screens'})
    summary = _text(obj['summary'], 2000)
    css = _text(obj['css'], _LIMIT, empty=True)
    screens = obj['screens']
    _require(type(screens) is list and 1 <= len(screens) <= 16)
    pages = set()
    clean = []
    for screen in screens:
        _require(type(screen) is dict and screen.keys() == {'id', 'title', 'html'})
        key = screen['id']
        _require(type(key) is str and _ID.fullmatch(key) and key not in pages)
        pages.add(key)
        clean.append(dict(id=key, title=_text(screen['title'], 100),
                          html=_text(screen['html'], _LIMIT)))
    _budget(obj, layered)
    _stylesheet(css)
    for screen in clean:
        fragment = _Fragment(pages, False).parse(screen['html'])
        if len(fragment) > _LIMIT:
            raise DesignSizeError('原型超过 80 KiB')
        screen['html'] = _text(fragment, _LIMIT)
    result = dict(summary=summary, css=css, screens=clean)
    _budget(result, layered)
    return result


def expand_design(obj: dict) -> dict:
    """Read one storage record. Never recursively expand, trust or execute its contents."""
    if not isinstance(obj, dict) or 'codec' not in obj:
        return _validate_plain(obj)
    _require(obj.keys() == {'codec', 'data'} and obj['codec'] == _CODEC
             and type(obj['data']) is str and len(obj['data']) <= _LIMIT)
    _size(obj)
    try:
        data = base64.b64decode(obj['data'], validate=True)
        _require(base64.b64encode(data).decode('ascii') == obj['data'])
        stream = zlib.decompressobj()
        raw = stream.decompress(data, _EXPANDED + 1)
        _require(_LIMIT < len(raw) <= _EXPANDED and stream.eof
                 and not stream.unconsumed_tail and not stream.unused_data)
        plain = json.loads(raw.decode('utf-8'))
        clean = _validate_plain(plain, layered=True)
        # Also reject duplicate keys, non-canonical bytes and normalization drift.
        _require(encode(clean).encode() == raw)
        return clean
    except (zlib.error, ValueError, TypeError, RecursionError, OverflowError):
        raise ValueError('压缩原型不完整或未通过校验') from None


def validate_design(obj: dict) -> dict:
    """Validate a persisted representation without ever recompressing an existing version."""
    clean = expand_design(obj)
    return obj if 'codec' in obj else clean


_CLASS_TOKEN = re.compile(r'\.([a-zA-Z_][a-zA-Z0-9_-]*)')


def _rename_classes(doc, transform):
    # Only run on the checked CSS subset: braces in strings, comments, escapes
    # and attribute selectors are disallowed. Never patch declaration values,
    # prose, page IDs, link destinations or non-class HTML attributes.
    parts = re.split('([{}])', doc['css'])
    for i in range(1, len(parts), 2):
        if parts[i] == '{' and not parts[i - 1].lstrip().startswith('@media'):
            parts[i - 1] = _CLASS_TOKEN.sub(lambda m: '.' + transform(m[1]), parts[i - 1])
    pages = {s['id'] for s in doc['screens']}
    screens = [dict(s, html=_Fragment(pages, False, transform).parse(s['html'])) for s in doc['screens']]
    return dict(doc, css=''.join(parts), screens=screens)


def _compact_classes(obj):
    _stylesheet(obj['css'])
    counts = Counter()

    def observe(name):
        counts[name] += 1
        return name

    # Parse every fragment through the original allowlist before rewriting.
    # One bijection includes unused CSS classes, avoiding accidental matches.
    normalized = _rename_classes(obj, observe)
    if _bytes(normalized) > 96 * 1024 or not counts:
        raise DesignSizeError('原型超过 80 KiB')
    aliases = (''.join(parts) for length in (1, 2, 3)
               for parts in product(string.ascii_letters, repeat=length))
    names = {name: next(aliases) for name, _ in counts.most_common()}
    # Recheck both byte budgets, markup and CSS. Publish/render validate again.
    return validate_design(_rename_classes(normalized, names.__getitem__))


def _decoration_css(css):
    """Drop only the literal inert hint on a simple decorative pseudo-element.

    New drafts only. No change to the CSS allowlist, inline styles, content,
    grouped selectors, real controls or any saved stylesheet.
    """
    if 'pointer-events' not in css:
        return css
    parts = re.split('([{}])', css)
    for i in range(1, len(parts), 2):
        if parts[i] == '{' and re.fullmatch(r'\.[A-Za-z_][A-Za-z0-9_-]{0,79}::(?:before|after)',
                                             parts[i - 1].strip()):
            parts[i + 1] = ';'.join(item for item in parts[i + 1].split(';')
                                    if not re.fullmatch(r'\s*pointer-events\s*:\s*none\s*', item))
    return ''.join(parts)


def prepare_generated_design(obj):
    """Only the server can pack a new plain draft; the model cannot supply a codec."""
    _require(type(obj) is dict and obj.keys() == {'summary', 'css', 'screens'}
             and type(obj['css']) is str)
    if _bytes(obj) > _EXPANDED:
        raise DesignSizeError('原型超过多屏草稿上限')
    obj = dict(obj, css=_decoration_css(obj['css']))
    try:
        return _validate_plain(obj)
    except DesignSizeError:
        pass
    if _bytes(obj) <= 96 * 1024:
        try:
            return _compact_classes(obj)
        except DesignSizeError:
            pass  # Only a size failure may fall through. Never suppress a content error.
    clean = _validate_plain(obj, layered=True)
    raw = encode(clean).encode()
    if len(raw) <= _LIMIT:
        return _validate_plain(clean)
    stored = {'codec': _CODEC, 'data': base64.b64encode(zlib.compress(raw, 9)).decode('ascii')}
    _size(stored)
    _require(expand_design(stored) == clean)
    return stored


_BASE = """
*{box-sizing:border-box}
body{margin:0;height:100vh;height:100dvh;display:flex;flex-direction:column;font:16px/1.5 system-ui,sans-serif}
body>input{position:absolute;width:1px;height:1px;clip-path:inset(50%)}
body>nav{display:flex;overflow:auto;flex:none;gap:6px;padding:6px;background:#f1f5f9}
body>nav label{padding:4px 12px;border-radius:6px;white-space:nowrap;font-size:14px}
label{cursor:pointer}
[data-page]{display:none;flex:1;min-height:0;overflow:auto;contain:paint;isolation:isolate}
[data-canvas]{min-height:100%}
"""
_CSP = "default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'; script-src 'none'"


def render_design(obj: dict, page: str | None = None) -> str:
    doc = expand_design(obj)
    screens = doc['screens']
    pages = {s['id'] for s in screens}
    if page is None:
        page = screens[0]['id']
    _require(type(page) is str and page in pages)
    controls, tabs, views, rules = [], [], [], []
    # srcdoc inherits its embedding document's base URL. Labels never resolve a URL.
    for screen in screens:
        key, title = screen['id'], escape(screen['title'])
        ident = 'ds-' + key
        checked = ' checked' if page == key else ''
        controls.append(f'<input type="radio" name="ds-page" id="{ident}" aria-label="{title}"{checked}>')
        tabs.append(f'<label for="{ident}">{title}</label>')
        fragment = _Fragment(pages, True).parse(screen['html'])
        views.append(f'<div data-page="{key}"><div data-canvas>{fragment}</div></div>')
        rules.append(f'#{ident}:checked~[data-page="{key}"]{{display:block}}'
                     f'#{ident}:checked~nav label[for="{ident}"]{{background:#1e40af;color:white}}'
                     f'#{ident}:focus-visible~nav label[for="{ident}"]{{outline:2px solid #2563eb}}')
    nav = '<nav aria-label="页面切换">' + ''.join(tabs) + '</nav>' if len(tabs) > 1 else ''
    html = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(doc["summary"])}</title><style>'
            + _BASE + ''.join(rules) + _stylesheet(doc['css']) + '</style></head><body>'
            + ''.join(controls) + nav + ''.join(views) + '</body></html>')
    if 'codec' in obj and len(html.encode()) > 256 * 1024:
        raise DesignSizeError('原型超出离线预览容量')
    return html
