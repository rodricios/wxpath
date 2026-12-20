"""Browser smoke test for click pagination against a local HTTP server."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from aiohttp import web

from wxpath import CrawlLimits, astream
from wxpath.core.runtime.engine import WXPathEngine
from wxpath.http.client.crawler import PlaywrightCrawler


@pytest_asyncio.fixture
async def pages() -> AsyncIterator[tuple[str, list[str]]]:
    """Serve local documents and record requests made by Chromium and robots policy."""
    pytest.importorskip('playwright.async_api')
    pytest.importorskip('playwright_stealth')

    paths = []
    documents = {
        '/one': "<li>one</li><a id='next' href='/two'>Next</a>",
        '/two': "<li>two</li><img src='/missing'>",
        '/start': "<li>one</li><a id='next' href='/failure'>Next</a>",
        '/failure': "<li>error page</li><a id='next' href='/two'>Next</a>",
        '/outside': "<li>one</li><a id='next' href='http://localhost:45678/no'>Next</a>",
        '/link': "<li>one</li><a id='next' href='/blocked'>Next</a>",
        '/blocked': "<li>blocked</li>",
        '/dynamic': """<li>one</li><button id="next" onclick="
            document.querySelector('li').textContent='two';this.disabled=true">Next</button>""",
    }

    async def handle(request: web.Request) -> web.Response:
        paths.append(request.path)
        if request.path == '/robots.txt':
            return web.Response(text='User-agent: *\nDisallow: /blocked\n')
        if request.path not in documents:
            raise web.HTTPNotFound()
        return web.Response(
            text=f'<html><body>{documents[request.path]}</body></html>',
            content_type='text/html',
            status=500 if request.path == '/failure' else 200,
        )

    app = web.Application()
    app.router.add_get('/{path}', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, '127.0.0.1', 0).start()
        yield f'http://127.0.0.1:{runner.addresses[0][1]}', paths
    finally:
        await runner.cleanup()


async def _run(url: str, limits=None, **options) -> list:
    expression = f"url('{url}')//wx:paginate(//li/text(),click=//*[@id='next'],pages=3)"
    crawler = PlaywrightCrawler(concurrency=1, per_host=1, **options)
    engine = WXPathEngine(crawler=crawler, yield_errors=True, limits=limits)
    return await asyncio.wait_for(_collect(engine.run(expression, max_depth=0)), timeout=30)


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['/one', '/dynamic'])
async def test_click_with_default_robots_policy(pages, path: str) -> None:
    origin, paths = pages
    rows = await _run(origin + path)
    assert paths[0] == '/robots.txt'
    assert rows == ['one', 'two']


@pytest.mark.asyncio
async def test_default_policy_blocks_disallowed_seed(pages) -> None:
    origin, paths = pages
    error, = await _run(origin + '/blocked')
    assert error['status'] == 403
    assert paths == ['/robots.txt']


@pytest.mark.asyncio
async def test_failed_navigation_preserves_prior_rows_and_reports_clicked_url(pages) -> None:
    origin, paths = pages
    first, error = await _run(origin + '/start', respect_robots=False)
    assert first == 'one'
    assert error['reason'] == 'bad_status'
    assert error['status'] == 500
    assert error['url'] == origin + '/failure'
    assert '/two' not in paths
    assert '/robots.txt' not in paths


async def _collect(results):
    return [row async for row in results]


@pytest.mark.asyncio
async def test_robots_blocks_clicked_document_before_fetch(pages) -> None:
    origin, paths = pages
    first, error = await _run(origin + '/link')
    assert first == 'one'
    assert error['status'] == 403
    assert error['url'] == origin + '/blocked'
    assert '/blocked' not in paths


@pytest.mark.asyncio
async def test_browser_budget_stops_before_click(pages) -> None:
    origin, paths = pages
    assert await _run(origin + '/one', CrawlLimits(max_requests=1)) == ['one']
    assert '/two' not in paths


@pytest.mark.asyncio
async def test_browser_domain_filter_blocks_external_document(pages) -> None:
    origin, _ = pages
    limits = CrawlLimits(allowed_domains={'127.0.0.1'})
    first, error = await _run(origin + '/outside', limits)
    assert first == 'one'
    assert error['status'] == 403
    assert error['url'] == 'http://localhost:45678/no'


@pytest.mark.asyncio
async def test_public_api_selects_browser_for_clicks(pages) -> None:
    origin, paths = pages
    expr = f"url('{origin}/one')//wx:paginate(//li/text(),click=//*[@id='next'],pages=2)"
    assert await asyncio.wait_for(_collect(astream(expr)), timeout=30) == ['one', 'two']
    assert paths[0] == '/robots.txt'
