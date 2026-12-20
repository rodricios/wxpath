"""Local HTTP regression coverage for independent engine runs."""

import asyncio

import pytest
import pytest_asyncio
from aiohttp import web

from wxpath.core.runtime.engine import WXPathEngine
from wxpath.http.client.crawler import Crawler


@pytest_asyncio.fixture
async def site():
    requests = []

    async def handle(request: web.Request) -> web.Response:
        requests.append(request)
        return web.Response(text='<li>alpha</li><li>beta</li>', content_type='text/html')

    app = web.Application()
    app.router.add_get('/', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, '127.0.0.1', 0).start()
        yield f"http://127.0.0.1:{runner.addresses[0][1]}/", requests
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_repeated_runs_fetch_again(site):
    url, requests = site
    engine = WXPathEngine(crawler=Crawler(respect_robots=False))
    for _ in range(2):
        rows = [row async for row in engine.run(f"url('{url}')//li/text()", 0)]
        assert rows == ['alpha', 'beta']
    assert len(requests) == 2


@pytest.mark.asyncio
async def test_headers_reach_server(site):
    url, requests = site
    engine = WXPathEngine(crawler=Crawler(headers={'X-Example': 'demo'}, respect_robots=False))
    assert [row async for row in engine.run(f"url('{url}')//li/text()", 0)]
    assert requests[0].headers.get('X-Example') == 'demo'


@pytest.mark.asyncio
async def test_close_stops_submitter(site):
    url, _ = site
    before = asyncio.all_tasks()
    engine = WXPathEngine(crawler=Crawler(respect_robots=False))
    stream = engine.run(f"url('{url}')//li/text()", 0)
    assert await anext(stream) == 'alpha'
    await stream.aclose()
    assert not [t for t in asyncio.all_tasks() - before if 'submitter' in str(t.get_coro())]
