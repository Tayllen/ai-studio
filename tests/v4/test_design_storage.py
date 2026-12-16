"""Large prototypes stay bounded before/after normalization, storage and expansion."""
import base64
import json
import unittest
import zlib
from copy import deepcopy

from core.v4 import design_document as documents
from core.v4.design_review import encode


def multipage():
    return dict(summary='Review prototype · 中文',
                css='.paper::after{content:"印";pointer-events:none}' +
                    ''.join(f'.block{i}{{color:#124734;padding:4px}}' for i in range(800)),
                screens=[dict(id=f'p{i}', title=f'第 {i} 屏',
                              html=f'<main class="paper"><a href="#p{(i+1)%16}">继续</a>' +
                              ('<p>演示</p>' * 335) + '</main>') for i in range(16)])


def envelope(data):
    return {'codec': 'zlib-json-v1', 'data': base64.b64encode(zlib.compress(data)).decode('ascii')}


class StorageTest(unittest.TestCase):
    def test_large_multi_page_roundtrip_and_legacy_identity(self):
        obj = multipage()
        raw = deepcopy(obj)
        self.assertGreater(len(encode(obj).encode()), 96 * 1024)
        with self.assertRaises(documents.DesignSizeError):
            documents.validate_design(obj)
        stored = documents.prepare_generated_design(obj)
        self.assertEqual(obj, raw)
        self.assertEqual(stored['codec'], 'zlib-json-v1')
        self.assertLessEqual(len(encode(stored).encode()), 80 * 1024)
        self.assertEqual(documents.validate_design(stored), stored)
        clean = documents.expand_design(stored)
        self.assertEqual(clean, dict(obj, css=obj['css'].replace(';pointer-events:none', '')))
        self.assertEqual(documents.prepare_generated_design(clean), stored)
        preview = documents.render_design(stored, 'p15')
        self.assertIn('id="ds-p15"', preview)
        self.assertEqual(preview.count('演示'), 335 * 16)
        self.assertIn('for="ds-p0"', preview)
        self.assertIn('Content-Security-Policy', preview)
        self.assertLessEqual(len(preview.encode()), 256 * 1024)
        small = dict(obj, css='', screens=[dict(id='a', title='A', html='<p>Hi</p>')])
        self.assertEqual(documents.expand_design(small), small)
        self.assertEqual(documents.prepare_generated_design(small), small)
        self.assertEqual(documents.render_design(small), documents.render_design(documents.validate_design(small)))

    def test_no_model_envelopes_or_unchecked_packed_markup(self):
        obj = multipage()
        obj['css'] = obj['css'].replace(';pointer-events:none', '')
        valid = envelope(encode(obj).encode())
        with self.assertRaises(ValueError):
            documents.prepare_generated_design(valid)
        for injection in ('<script>bad()</script>', '<a href="https://example.invalid">lost</a>',
                          '<b onclick="stop()">x</b>', '<a href="#absent">lost</a>'):
            unsafe = deepcopy(obj)
            unsafe['screens'][-1]['html'] += injection
            for call, arg in [(documents.prepare_generated_design, unsafe),
                              (documents.render_design, envelope(encode(unsafe).encode()))]:
                with self.subTest(injection=injection), self.assertRaises(ValueError):
                    call(arg)
        for rule in ('p{pointer-events:none}', '.a::before,.b{pointer-events:none}',
                     '.a::before{pointer-events:auto}', '.a::before{pointer-events:none;background:url(x)}',
                     '.a::after{pointer-events:none!important}', 'a::after{behavior:none}'):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                documents.prepare_generated_design(dict(obj, css=obj['css'] + rule))

    def test_decompression_bounds_strict_stream_and_canonical_json(self):
        original = multipage()
        original['css'] = original['css'].replace(';pointer-events:none', '')
        raw = encode(original).encode()
        valid = envelope(raw)
        data = base64.b64decode(valid['data'])
        bad = [dict(valid, codec='other'), dict(valid, extra='x'), dict(valid, data=None),
               dict(valid, data='!'), dict(valid, data='A' * (80 * 1024)),
               envelope(b'a' * (128 * 1024 + 1)), envelope(b'\xff'), envelope(encode(valid).encode()),
               envelope(b'{"summary":"bad",' + raw[1:]), envelope(b' ' + raw)]
        for damaged in [data[:-1], data + b'x', data + data, b'not zlib']:
            bad.append(dict(valid, data=base64.b64encode(damaged).decode()))
        for i, record in enumerate(bad):
            with self.subTest(case=i), self.assertRaises(ValueError):
                documents.render_design(record)

    def test_packed_storage_and_rendered_html_have_separate_hard_bounds(self):
        import random
        import string
        rng = random.Random(44)
        def text(size):
            return ''.join(rng.choices(string.ascii_letters + string.digits, k=size))
        obj = multipage()
        obj['css'] = ''.join(f'.c{i}{{content:"{text(1800)}"}}' for i in range(24))
        for page in obj['screens']:
            page['html'] = '<p>' + text(4250) + '</p>'
        self.assertLess(len(encode(obj).encode()), 128 * 1024)
        self.assertGreater(len(encode(envelope(encode(obj).encode())).encode()), 80 * 1024)
        with self.assertRaises(documents.DesignSizeError):
            documents.prepare_generated_design(obj)
        # Many tiny allowed selectors expand to long scoped rules in the renderer.
        packed = documents.prepare_generated_design(dict(multipage(), css='p{}' * 14000))
        with self.assertRaises(documents.DesignSizeError):
            documents.render_design(packed)

    def test_no_large_single_page_or_oversize_sections_even_if_compressible(self):
        obj = multipage()
        obj['css'] = obj['css'].replace(';pointer-events:none', '')
        one = dict(obj, screens=[dict(id='p0', title='page', html='x' * 70000)])
        for candidate in [one, dict(obj, css='p{color:red}' * 4200),
                          dict(obj, css='p{color:red}' * 7000),
                          dict(obj, screens=obj['screens'] + [dict(id='last', title='17', html='x')])]:
            with self.assertRaises(ValueError):
                documents.prepare_generated_design(candidate)
        for chars in ['中' * 6000, '>' * 4000]:
            copy = deepcopy(obj)
            copy['screens'][0]['html'] += chars
            with self.assertRaises(documents.DesignSizeError):
                documents.prepare_generated_design(copy)
