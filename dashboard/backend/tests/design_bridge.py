"""Local pipe for Playwright → ASGI. Never bind a socket or open an installed store."""
import asyncio
import base64
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from fastapi import FastAPI


def bookshop(revised):
    brand = '#204f43' if revised else '#25365b'
    accent = '#eeb57c' if revised else '#b7d3ff'
    cta = '阅读本周推荐  →' if revised else '查看书目  →'
    css = '''body{background:#faf8f3;color:#293831;font-family:Arial,"Microsoft YaHei",sans-serif}
    main{padding:22px;max-width:1000px;margin:auto}header,.line,.row{display:flex;align-items:center;justify-content:space-between;gap:12px}
    header{padding:4px 0 22px;font-size:21px;letter-spacing:2px;font-weight:700}small{font-size:12px;letter-spacing:1px;color:#727b72}
    section{background:BRAND;color:#fff;border-radius:18px;padding:28px 22px;position:relative;overflow:hidden}
    section small{color:ACCENT;font-weight:600;letter-spacing:2px}h1{font:36px/1.22 Georgia,"Microsoft YaHei",serif;margin:20px 0 12px}
    p{margin:10px 0 18px;color:#e5e9ed;font-size:14px}a{display:inline-block;background:ACCENT;color:#162d28;padding:12px 16px;border-radius:9px;font-size:14px;font-weight:bold}
    .line{margin:26px 0 14px}h2{font-size:18px;margin:0}article{display:flex;gap:16px;padding:12px 0;border-bottom:1px solid #dfdfd8;align-items:center}
    .book{width:65px;height:84px;background:linear-gradient(115deg,#dfac7e,#bc7651);color:#fff2d7;padding:10px 9px;border-radius:3px 6px 6px 3px;box-shadow:inset 4px 0 #83412c;font-size:14px;letter-spacing:2px}
    .blue{background:linear-gradient(130deg,#688e92,#35525e);box-shadow:inset 4px 0 #243f4b}
    .light{background:linear-gradient(115deg,#c7b794,#897953);box-shadow:inset 4px 0 #665840}
    strong{display:block;font-size:17px;margin:0 0 6px}.price{margin-left:auto;color:BRAND;font-weight:bold;font-size:17px}
    @media (min-width:640px){main{padding:34px 46px}section{padding:42px}h1{font-size:50px}.books{display:grid;grid-template-columns:repeat(3,1fr);gap:20px}.price{font-size:15px}article{flex-wrap:wrap}}'''.replace('BRAND',brand).replace('ACCENT',accent)
    home = f'''<main><header>拾光书店<small>书架　 · 　我的</small></header>
    <section><small>本周荐读　/　VOL. 12</small><h1>山间来信</h1><p>十六封手写信，寄自四季的山野。</p><a href="#detail">{cta}</a></section>
    <div class="line"><h2>新书上架</h2><small>12 月精选</small></div><div class="books">
    <article><div class="book">云与<br>山</div><div><strong>云与山</strong><small>林禾　/　自然随笔</small></div><span class="price">¥ 48</span></article>
    <article><div class="book blue">海岸<br>手记</div><div><strong>海岸手记</strong><small>路远　/　旅行文学</small></div><span class="price">¥ 56</span></article>
    <article><div class="book light">慢的<br>练习</div><div><strong>慢的练习</strong><small>白鹿　/　生活美学</small></div><span class="price">¥ 39</span></article></div></main>'''
    return {'summary': '松绿与暖杏色搭配，突出新书主按钮。' if revised else '深蓝主题，首页突出本周荐书。',
            'css':css, 'screens':[{'id':'home','title':'书店首页','html':home},
            {'id':'detail','title':'图书详情','html':'<main><header>图书详情</header><section><h1>山间来信</h1><p>一段关于四季与远方的旅行。</p><a href="#home">返回书店</a></section></main>'}]}


async def run():
    with TemporaryDirectory() as d:
        from dashboard.backend import settings
        settings.DASHBOARD_ROOT = Path(d)
        settings.WORKSPACE_DIR = Path(d)/'workspace'
        from dashboard.backend.api import jobs, designs
        from dashboard.backend.services import designs as service
        from dashboard.backend import security
        assert jobs.store.db_path.is_relative_to(Path(d))
        security.CONTROL_KEY = input().strip()
        assert len(security.CONTROL_KEY) == 36
        app = FastAPI()
        app.include_router(designs.router)
        app.include_router(jobs.router)
        store = jobs.store
        ident = store.submit('拾光书店 · 界面评审示例', 'fictional, offline only')['id']
        store.claim_next()
        store.save_plan(ident, {'targets': ['web'], 'tasks': [
            dict(id='D1', role='designer', title='图书卡片规范', dependencies=[], deliverables=['design/card.md']),
            dict(id='F1', role='frontend_web', title='书店首页', dependencies=['D1'], deliverables=['frontend/web/book.vue']),
        ]})
        assert store.approve(ident)

        def generate(revised):
            job = store.claim_next()
            assert job['status'] == 'designing'
            request = service.generation_input(store, job)
            assert bool(request['feedback']) is revised
            assert service.publish(store, ident, request, bookshop(revised))
        generate(False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:7979') as client:
            for line in sys.stdin:
                payload = json.loads(line)
                path = payload['path']
                start = f'/api/jobs/{ident}/start'
                headers = payload['headers']
                assert (path == '/api/designs' or path.startswith('/api/designs/'+ident+'/')
                        or (payload['method'] == 'GET' and path in
                            ('/api/jobs', '/api/jobs?monitor=true', f'/api/jobs/{ident}/plan-summary'))
                        or (payload['method'] == 'POST' and path == start))
                assert ('X-AI-Studio-Key' in headers) == (path == start)
                resp = await client.request(payload['method'], path, headers=headers, content=payload.get('body'))
                if resp.is_success and path.endswith('/revise'):
                    generate(True)
                if resp.is_success and path.endswith('/approve'):
                    saved = store.get(ident)
                    assert saved['status'] == 'awaiting_start' and saved['project_id'] is None
                    assert service.index(store)[0]['approved_version'] == 2 and store.claim_next() is None
                    body = {'updated_at': saved['updated_at']}
                    for hdr in ({}, {'X-AI-Studio-Key': 'wrong'}):
                        assert (await client.post(start, json=body, headers=hdr)).status_code == 401
                    assert store.get(ident) == saved and store.claim_next() is None
                if path == start:
                    assert resp.status_code == 200 and resp.json()['status'] == 'approved'
                    authorized = store.claim_next()
                    assert authorized['status'] == 'developing' and authorized['id'] == ident
                    assert service.approved_job(store, authorized)['plan']['design_review']['version'] == 2
                    assert not settings.WORKSPACE_DIR.exists()  # never invoke the actual worker
                print(json.dumps({'status':resp.status_code,'contentType':resp.headers['content-type'],
                                  'body':base64.b64encode(resp.content).decode()}),flush=True)


if __name__ == '__main__':
    asyncio.run(run())
