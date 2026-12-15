import json
import unittest
from html.parser import HTMLParser

from core.v4.design_document import DESIGN_FORMAT, render_design, validate_design


def design(html='<p>中文 &amp; English</p>', css=''):
    return {'summary': '原型', 'css': css, 'screens': [
        {'id': 'home', 'title': '首页', 'html': html},
        {'id': 'details', 'title': '详情', 'html': '<a href="#home">返回</a>'}]}


class Tags(HTMLParser):
    def __init__(self, doc):
        super().__init__()
        self.tags = []
        self.feed(doc)
        self.close()

    def handle_starttag(self, name, attrs):
        self.tags.append((name, dict(attrs)))

    def attrs(self, name):
        return [a for t, a in self.tags if t == name]


class DesignTest(unittest.TestCase):
    def reject(self, obj):
        with self.assertRaises(ValueError):
            validate_design(obj)
        with self.assertRaises(ValueError):
            render_design(obj)

    def test_prompt_example_and_normalization(self):
        example = json.loads(next(line for line in DESIGN_FORMAT.splitlines() if line.startswith('{')))
        before = json.dumps(example)
        clean = validate_design(example)
        self.assertEqual(validate_design(clean), clean)
        self.assertEqual(json.dumps(example), before)
        self.assertIn('href="#detail"', clean['screens'][0]['html'])
        self.assertIn('<label for="ds-detail">', render_design(clean))

    def test_css_and_components(self):
        obj = design("""
        <header class="menu top"><a href="#details"><strong>继续 →</strong></a></header>
        <main><table><tbody><tr><th colspan="2">标题</th></tr></tbody></table>
        <div style="font-family:'中文字体', sans-serif; color: #fff">示例<br/>文字</div>
        <button type="button">示例</button></main>
        """, """
        :root { --brand: #22c55e; }
        body { font-family:"PingFang SC", sans-serif; }
        .menu.top > a:hover, h1 { color:var(--brand); display:flex; gap: 1.5rem; }
        main { display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));
               background:linear-gradient(90deg,rgba(1,2,3,.2),#fff); width:calc(100% - 12px) }
        @media screen and (max-width: 640px) { .menu {padding:4px} main {display:block} }
        h1::before{content:'你好'}""")
        html = render_design(obj)
        self.assertIn('[data-page] .menu.top > label:hover,[data-page] h1', html)
        self.assertIn('[data-page] [data-canvas]', html)
        self.assertIn('@media screen and (max-width: 640px)', html)
        self.assertIn('你好', html)

    def test_no_browsing_context_navigation(self):
        obj = design('<a class="card" href="#details">下一页</a>')
        for page, chosen in ((None, 'home'), ('details', 'details')):
            doc = render_design(obj, page)
            tags = Tags(doc)
            self.assertTrue(doc.startswith('<!doctype html>') and doc.endswith('</html>'))
            self.assertFalse({'a', 'script', 'base', 'form', 'link', 'iframe'} & {t for t, _ in tags.tags})
            self.assertFalse(any('href' in attrs or 'src' in attrs for _, attrs in tags.tags))
            inputs = tags.attrs('input')
            self.assertEqual([a['id'] for a in inputs if 'checked' in a], ['ds-' + chosen])
            self.assertEqual({a['type'] for a in inputs}, {'radio'})
            self.assertEqual(len({a['name'] for a in inputs}), 1)
            self.assertEqual({a['for'] for a in tags.attrs('label')}, {a['id'] for a in inputs})
            for key in ('home', 'details'):
                self.assertIn(f'#ds-{key}:checked~[data-page="{key}"]', doc)
            csp = next(a['content'] for a in tags.attrs('meta') if a.get('http-equiv') == 'Content-Security-Policy')
            for rule in ("default-src 'none'", "base-uri 'none'", "form-action 'none'", "style-src 'unsafe-inline'"):
                self.assertIn(rule, csp)
        for page in ('missing', '', '#home', [], '../'):
            with self.assertRaises(ValueError):
                render_design(obj, page)

    def test_escaped_text_stays_text(self):
        obj = design('<p title="&quot; onclick=&quot;x">&lt;script&gt; &amp; &#20013;</p>')
        obj['summary'] = '</title><script>alert(0)</script>'
        obj['screens'][0]['title'] = '"><img src=x onerror=x>'
        doc = render_design(obj)
        tags = Tags(doc)
        self.assertFalse(tags.attrs('img') or tags.attrs('script'))
        self.assertEqual(tags.attrs('p'), [{'title': '" onclick="x'}])
        self.assertEqual(validate_design(validate_design(obj)), validate_design(obj))

    def test_schema(self):
        for obj in (None, [], {}, dict(design(), extra=True), dict(design(), screens=[]),
                    dict(design(), summary=' '), dict(design(), css=None),
                    dict(design(), screens=[None]), dict(design(), summary='\ud800')):
            self.reject(obj)
        for change in (dict(id='Home'), dict(id='details'), dict(id='a/b'), dict(id='a'*33),
                       dict(id=None), dict(title=''), dict(title=1), dict(html=' '), dict(js='x')):
            obj = design()
            obj['screens'][0].update(change)
            self.reject(obj)

    def test_size_and_count_limits(self):
        obj = design()
        obj['screens'] = [dict(id=f'p{i}', title='页', html='<div>页</div>') for i in range(16)]
        validate_design(obj)
        obj['screens'].append(dict(id='more', title='页', html='hi'))
        self.reject(obj)
        self.reject(design('中' * 28000))
        self.reject(design('>' * 22000))  # Expanded escaping also counts.
        self.reject(design('<section>' * 41 + '</section>' * 41))
        self.reject(design('<br>' * 2049))

    def test_reject_unsafe_html(self):
        for html in ('<SCRIPT>alert(1)</SCRIPT>', '<form></form>', '<iframe></iframe>',
                     '<meta http-equiv="refresh" content="1;url=//evil">',
                     '<base href="//evil">', '<style>body{color:red}</style>',
                     '<img src="https://evil/">', '<svg onload="alert(1)"></svg>',
                     '<a href="//evil">x</a>', '<a href="javascript:alert(1)">x</a>',
                     '<a href="&#106;avascript:x">x</a>', '<a href="#other">x</a>',
                     '<a href="#home" target="_top">x</a>', '<a href="#home" ping="/x">x</a>',
                     '<a href="#home"><button>x</button></a>', '<a>x</a>',
                     '<button formaction="/submit">x</button>', '<input>', '<label for="ds-home">x</label>',
                     '<div onclick="evil()">x</div>', '<div id="ds-home">x</div>',
                     '<div CLASS="x" class="q"></div>', '<p data-x="x">x</p>',
                     '<p style="background:u&#114;l(//evil)">x</p>', '<!--x-->', '<!doctype html>',
                     '<div></p>', '<div>', '<a href="#home" href="javascript:x">x</a>'):
            with self.subTest(html=html):
                self.reject(design(html))

    def test_reject_unsafe_css(self):
        for css in ('@import "https://evil";', '@font-face{font-family:x;src:url(//evil)}',
                    'p{background:URL(//evil)}', 'p{background:image-set("//evil" 1x)}',
                    'p{background:-webkit-image-set("evil" 1x)}', r'p{background:u\72l(x)}',
                    'p{background:u/**/rl(x)}', 'p{--leak:url(x);color:var(--leak)}',
                    'p{behavior:evil}', 'p{width:expression(alert(1))}', 'p{content:attr(title)}',
                    'p{font-family:"</style><script>evil()</script>"}', 'body{color:red}!bad',
                    'input:checked~div{display:block}', '[data-page]{display:block}', ':has(*){color:red}',
                    '@media (max-width:600px){p{background:url(x)}}', '@media (width:10px){}',
                    '.x{color:red', 'div{color:red}}', 'p{color:rgb(1,2,3}', 'p{color:"unclosed}'):
            with self.subTest(css=css):
                self.reject(design(css=css))

    def test_error_does_not_reflect_content(self):
        with self.assertRaises(ValueError) as caught:
            render_design(design('<script>DO_NOT_REFLECT</script>'))
        self.assertNotIn('DO_NOT_REFLECT', str(caught.exception))


    def test_browser_tokenization_boundaries(self):
        self.reject(design('<p>text</p onclick=x>'))
        self.reject(design(css='p{background:"\r url(https://example.invalid) "}'))
        self.reject(design('<p style="background:&quot;&#13;url(//x)&quot;">x</p>'))
        self.reject(design(css='@media (max-width:600px){body{color:red}'))
        self.reject(design(css='@media (max-width:600px){@media (max-width:300px){p{color:red}}}'))

    def test_single_page(self):
        obj = design('<p>无脚本演示</p>')
        obj['screens'].pop()
        tags = Tags(render_design(obj))
        self.assertFalse(tags.attrs('nav'))
        self.assertEqual(len(tags.attrs('input')), 1)
        self.assertIn('checked', tags.attrs('input')[0])
