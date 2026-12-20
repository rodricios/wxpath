"""Local HTTP regression coverage for independent engine runs."""

import asyncio

import pytest
import pytest_asyncio
from aiohttp import web

from wxpath import CrawlLimits
from wxpath.core.runtime.engine import WXPathEngine
from wxpath.http.client.crawler import Crawler


@pytest_asyncio.fixture
async def site():
    requests = []

    async def handle(request: web.Request) -> web.Response:
        requests.append(request)
        if request.path == '/utf8':
            headline = '<a>News \u2013 \u201ctoday\u201d</a>'
            return web.Response(text=headline, content_type='text/html')
        if request.path == '/redirect':
            raise web.HTTPFound('/')
        return web.Response(text='<li>alpha</li><li>beta</li>', content_type='text/html')

    app = web.Application()
    app.router.add_get('/', handle)
    app.router.add_get('/redirect', handle)
    app.router.add_get('/utf8', handle)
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
async def test_http_charset_reaches_xpath(site):
    url, _ = site
    engine = WXPathEngine(respect_robots=False)
    rows = [row async for row in engine.run(f"url('{url}utf8')//a/text()", 0)]
    assert rows == ['News \u2013 \u201ctoday\u201d']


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


@pytest.mark.asyncio
async def test_cancel_releases_workers_and_allows_reuse(site):
    url, _ = site
    started = asyncio.Event()
    crawler = Crawler(concurrency=1, respect_robots=False)
    fetch = crawler._fetch_one

    async def hang(request):
        started.set()
        await asyncio.Event().wait()

    crawler._fetch_one = hang
    engine = WXPathEngine(crawler=crawler)
    stream = engine.run(f"url('{url}')//li/text()", 0)
    task = asyncio.create_task(anext(stream))
    await asyncio.wait_for(started.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not crawler._workers
    assert crawler._session is None
    crawler._fetch_one = fetch
    assert [row async for row in engine.run(f"url('{url}')//li/text()", 0)] == ['alpha', 'beta']


@pytest.mark.asyncio
async def test_submission_failure_propagates_without_hanging(site, monkeypatch):
    url, _ = site

    def fail(request):
        raise RuntimeError('cannot submit')

    crawler = Crawler(respect_robots=False)
    monkeypatch.setattr(crawler, 'submit', fail)
    stream = WXPathEngine(crawler=crawler).run(f"url('{url}')", 0)
    with pytest.raises(RuntimeError, match='cannot submit'):
        await asyncio.wait_for(anext(stream), 2)
    assert not crawler._workers


@pytest.mark.asyncio
async def test_timeout_is_terminal_and_releases_worker(site, monkeypatch):
    url, _ = site
    crawler = Crawler(concurrency=1, respect_robots=False, timeout=0.05)

    async def hang(request):
        await asyncio.Event().wait()

    monkeypatch.setattr(crawler, '_fetch_one', hang)
    stream = WXPathEngine(crawler=crawler, yield_errors=True).run(f"url('{url}')", 0)
    error = await asyncio.wait_for(anext(stream), 2)
    assert error['reason'] == 'timeout'
    with pytest.raises(StopAsyncIteration):
        await anext(stream)
    assert not crawler._workers


@pytest.mark.asyncio
async def test_reject_oversize_http_response(site):
    url, _ = site
    engine = WXPathEngine(
        crawler=Crawler(respect_robots=False),
        limits=CrawlLimits(max_response_bytes=5),
        yield_errors=True,
    )
    error, = [row async for row in engine.run(f"url('{url}')//li/text()", 0)]
    assert error['reason'] == 'response_too_large'
    assert engine.stats.errors == 1


@pytest.mark.asyncio
async def test_domain_filter_stops_automatic_redirect(site):
    url, requests = site
    engine = WXPathEngine(
        crawler=Crawler(respect_robots=False),
        limits=CrawlLimits(allowed_domains={'127.0.0.1'}),
        yield_errors=True,
    )
    error, = [row async for row in engine.run(f"url('{url}redirect')", 0)]
    assert error['status'] == 403
    assert [r.path for r in requests] == ['/redirect']
