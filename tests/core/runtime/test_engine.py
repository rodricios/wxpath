from __future__ import annotations

import asyncio

import pytest

from tests.utils import MockCrawler, MockCrawlerWithErrors
from wxpath.core.models import CrawlStrategy
from wxpath.core.runtime import engine
from wxpath.core.runtime.engine import WXPathEngine
from wxpath.hooks import registry
from wxpath.http.client.request import Request
from wxpath.http.client.response import Response


@pytest.mark.asyncio
async def test_hooks_can_drop_a_page_without_ending_the_crawl(monkeypatch):
    pages = {
        'http://test/': '<a href="/skip">skip</a><a href="/keep">keep</a>',
        'http://test/skip': '<p>skip</p>',
        'http://test/keep': '<p>keep</p>',
    }
    seen = []

    class Filter:
        async def post_fetch(self, ctx, body):
            seen.append((ctx.url, ctx.backlink, ctx.depth))
            return None if ctx.url.endswith('/skip') else body

        def post_parse(self, ctx, elem):
            return elem

    class Annotate:
        async def post_extract(self, value):
            return f'got {value}'

    monkeypatch.setattr(registry, '_global_hooks', {})
    registry.register(Filter)
    registry.register(Annotate)
    eng = WXPathEngine(crawler=MockCrawler(pages=pages))
    rows = eng.run("url('http://test/')//url(//a/@href)//p/text()", max_depth=1)
    assert await _collect_async(rows) == ['got keep']
    assert seen == [
        ('http://test/', None, 0),
        ('http://test/skip', 'http://test/', 1),
        ('http://test/keep', 'http://test/', 1),
    ]
    assert eng.stats.responses == 3


async def _collect_async(gen):
    """Consume an **async** generator and return a list of its items."""
    return [item async for item in gen]


class _HangingCrawler:
    """Crawler stub that never yields responses."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    def submit(self, request):
        return None

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(3600)
        raise StopAsyncIteration


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #
def test_engine_run__crawl(monkeypatch):
    """A single `url()` segment should yield the parsed root element."""
    pages = {
        "http://test/": b"<html><body><p>Hello</p></body></html>",
    }

    # Monkey‑patch network helpers.
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )

    expr = "url('http://test/')"

    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )

    assert len(results) == 1
    root = results[0]
    assert root.get("depth") == "0"
    assert root.base_url == "http://test/"


@pytest.mark.asyncio
async def test_engine_run__returns_when_seed_pipeline_is_terminal(monkeypatch):
    """Run should exit cleanly when seed processing yields no crawl work."""
    monkeypatch.setattr(engine, "Crawler", lambda *a, **k: _HangingCrawler())

    def _empty_operator(curr_elem, curr_segments, curr_depth):
        return []

    monkeypatch.setattr(engine, "get_operator", lambda *_: _empty_operator)

    eng = engine.WXPathEngine()
    results = await asyncio.wait_for(
        _collect_async(eng.run([object()], max_depth=0)),
        timeout=0.2,
    )

    assert results == []


def test_engine_run__crawl__crawl_with_xpath(monkeypatch):
    """
    Root page contains two links; both should be fetched concurrently at depth 1.
    """
    pages = {
        "http://test/": b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        "http://test/a.html": b"<html><body><p>A</p></body></html>",
        "http://test/b.html": b"<html><body><p>B</p></body></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()

    expr = "url('http://test/')//url(//@href)"

    
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=1)
        )
    )

    # Order should follow BFS discovery order.
    assert [e.base_url for e in results] == [
        "http://test/a.html",
        "http://test/b.html",
    ]
    assert all(e.get("depth") == "1" for e in results)


def test_engine_run__crawl_with_follow__extract(monkeypatch):
    """
    There are multiple links on the page; only one should be followed until the end.
    """
    pages = {
        "http://test/": b"""
            <html><body>
              <div class="quote"><p>"The only true wisdom is in knowing you know nothing."</p></div>
              <a class="next" href="a.html">A</a>
              <a href="X.html">X</a>
            </body></html>
        """,
        "http://test/a.html": b"""
            <html><body>
              <div class="quote"><p>"Knowing yourself is the beginning of all wisdom."</p></div>
              <a class="next" href="b.html">B</a>
              <a href="X.html">X</a>
            </body></html>
        """,
        "http://test/b.html": b"""
            <html><body>
              <div class="quote">
                <p>"There is only one good, knowledge, and one evil, ignorance."</p>
              </div>
              <a href="X.html">X</a>
            </body></html>
        """,
        "http://test/X.html": b"""
            <html><body>
              <div class="quote">
                <p>"You shall not pass!"</p>
              </div>
            </body></html>
        """,
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()

    expr = """
        url('http://test/', follow=//a[@class='next']/@href)
    """
    
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )

    assert [e.base_url for e in results] == [
        "http://test/",
        "http://test/a.html",
        "http://test/b.html",
    ]


def test_engine_run__crawl__crawl_with_xpath_2(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <main>
                <a href="a1.html">A</a>
                <a href="a2.html">B</a>
              </main>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a1.html': b"<html><body><p>Page A1</p></body></html>",
        'http://test/a2.html': b"<html><body><p>Page A2</p></body></html>",
        'http://test/b.html': b"<html><body><p>Page B</p></body></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()

    expr = "url('http://test/')//url(//main//a/@href)"
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=1)
        )
    )

    assert len(results) == 2
    assert results[0].get('depth') == '1'
    assert results[1].get('depth') == '1'
    assert {e.base_url for e in results} == {
        'http://test/a1.html',
        'http://test/a2.html',
    }


def test_engine_run__crawl__crawl_with_xpath_3(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <main>
                <a href="a1.html">A</a>
                <a href="a2.html">B</a>
                <a href="http://different/a3.html">C</a>
              </main>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a1.html': b"<html><body><p>Page A1</p></body></html>",
        'http://test/a2.html': b"<html><body><p>Page A2</p></body></html>",
        'http://test/b.html': b"<html><body><p>Page B</p></body></html>",
        'http://different/a3.html': b"<html><body><p>Page A3</p></body></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()

    expr = "url('http://test/')//url(//main//a/@href)"
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=1)
        )
    )

    assert len(results) == 3
    assert results[0].get('depth') == '1'
    assert results[1].get('depth') == '1'
    assert results[2].get('depth') == '1'
    assert {e.base_url for e in results} == {
        'http://test/a1.html',
        'http://test/a2.html',
        'http://different/a3.html'
    }


def test_engine_run__crawl__xpath__crawl_with_xpath(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <main>
                <a href="a1.html">A</a>
                <a href="a2.html">B</a>
              </main>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a1.html': b"<html><body><p>Page A1</p></body></html>",
        'http://test/a2.html': b"<html><body><p>Page A2</p></body></html>",
        'http://test/b.html': b"<html><body><p>Page B</p></body></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()

    expr = "url('http://test/')//main//a/url(@href)"
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=1)
        )
    )

    assert len(results) == 2
    assert results[0].get('depth') == '1'
    assert results[1].get('depth') == '1'
    assert {e.base_url for e in results} == {
        'http://test/a1.html',
        'http://test/a2.html',
    }


def test_engine_run__crawl__xpath__crawl_2(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <main>
                <a href="a1.html">A</a>
                <a href="a2.html">B</a>
              </main>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a1.html': b"<html><body><p>Page A1</p></body></html>",
        'http://test/a2.html': b"<html><body><p>Page A2</p></body></html>",
        'http://test/b.html': b"<html><body><p>Page B</p></body></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()

    expr = "url('http://test/')//main//a/@href/url(.)"
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=1)
        )
    )

    assert len(results) == 2
    assert results[0].get('depth') == '1'
    assert results[1].get('depth') == '1'
    assert {e.base_url for e in results} == {
        'http://test/a1.html',
        'http://test/a2.html',
    }


def test_engine_run__crawl__crawl__crawl(monkeypatch):
    pages = {
      'http://test/': b"<html><body><a href='lvl1.html'>L1</a></body></html>",
      'http://test/lvl1.html': b"<html><body><a href='lvl2.html'>L2</a></body></html>",
      'http://test/lvl2.html': b"<html><body><p>Reached L2</p></body></html>",
    }
    expr = "url('http://test/')//url(//@href)//url(//@href)"

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )

    assert len(results) == 1
    assert results[0].get('depth') == '2'
    assert results[0].base_url == 'http://test/lvl2.html'


def test_engine_run__crawl__crawl_with_xpath__xpath(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a.html': b"<html><body><a href='page1.html'>L2</a></body></html>",
        'http://test/b.html': b"<html><body><a href='page2.html'>L2</a></body></html>",
    }
    
    expr = "url('http://test/')//url(//@href)//a/@href"
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=1)
        )
    )

    assert len(results) == 2
    assert results == [
        'page1.html',
        'page2.html',
    ]


def test_engine_run__crawl__crawl_with_xpath__crawl_with_xpath__xpath(monkeypatch):
    pages = {
      'http://test/': b"<html><body><a href='lvl1.html'>L1</a></body></html>",
      'http://test/lvl1.html': b"<html><body><a href='lvl2.html'>L2</a></body></html>",
      'http://test/lvl2.html': b"<html><body><a href='lvl3.html'>L3</a></body></html>",
      'http://test/lvl3.html': b"<html><body><p>Reached L3</p></body></html>",
    }

    expr = "url('http://test/')//url(//@href)//url(//@href)//a/@href"

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )
    assert len(results) == 1
    assert results[0] == 'lvl3.html'


def test_engine_run__crawl_four_levels_and_query_and_max_depth_2(monkeypatch):
    pages = {
      'http://test/': b"<html><body><a href='lvl1.html'>L1</a></body></html>",
      'http://test/lvl1.html': b"<html><body><a href='lvl2.html'>L2</a></body></html>",
      'http://test/lvl2.html': b"<html><body><a href='lvl3.html'>L3</a></body></html>",
      'http://test/lvl3.html': b"<html><body><a href='lvl4.html'>L4</a></body></html>",
      'http://test/lvl4.html': b"<html><body><a href='lvl5.html'>L4</a></body></html>",
    }

    expr = "url('http://test/')//url(//@href)//url(//@href)//a/@href"
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )
    assert len(results) == 1
    assert results[0] == 'lvl3.html'


# Test multiple crawls with filtered (e.g., `url(@href[starts-with(., '/wiki/')])`) crawl
def test_engine_run__filtered_crawl(monkeypatch):
    pages = {
      'http://test/': b"""
            <html><body>
              <a href="lvl1a.html">A</a>
              <a href="lvl1b.html">B</a>
            </body></html>
        """,
      'http://test/lvl1a.html': b"<html><body><a href='lvl2.html'>L2</a></body></html>",
      'http://test/lvl1b.html': b"<html><body><a href='lvl99999.html'>L99999</a></body></html>",
      'http://test/lvl2.html': b"<html><body><a href='lvl3.html'>L3</a></body></html>",
      'http://test/lvl3.html': b"<html><body><p>Reached L3</p></body></html>",
    }
    
    expr = "url('http://test/')//url(//@href[starts-with(., 'lvl1a')])//a/@href"
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )
    assert len(results) == 1
    assert results[0] == 'lvl2.html'


# Test infinite crawl using ///url()
def test_engine_run__infinite_crawl_max_depth_uncapped(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a.html': b"<html><body><a href='a1.html'>L2</a></body></html>",
        'http://test/b.html': b"<html><body><a href='b1.html'>L2</a></body></html>",
        'http://test/a1.html': b"<html><body></body></html>",
        'http://test/b1.html': b"<html><body></body></html>",
    }
    
    expr = "url('http://test/')///url(//@href)"
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=9999)
        )
    )

    assert len(results) == 4
    assert [e.base_url for e in results] == [
        'http://test/a.html',
        'http://test/b.html',
        'http://test/a1.html',
        'http://test/b1.html',
    ]


def test_engine_run__infinite_crawl_max_depth_1(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a.html': b"<html><body><a href='a1.html'>L2</a></body></html>",
        'http://test/b.html': b"<html><body><a href='b1.html'>L2</a></body></html>",
        'http://test/a1.html': b"<html><body><a href='a2.html'>L3</a></body></html>",
        'http://test/b1.html': b"<html><body><a href='b2.html'>L3</a></body></html>",
    }
    expr = "url('http://test/')///url(//@href)"
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=1)
        )
    )
    assert len(results) == 2
    assert [e.base_url for e in results] == [
        'http://test/a.html',
        'http://test/b.html',
    ]


@pytest.mark.asyncio
async def test_engine_allow_redirects_accepts_3xx(monkeypatch):
    """When allow_redirects=True, 3xx responses are accepted."""
    target_url = "http://redirect.test/"
    responses = {
        target_url: Response(
            request=Request(target_url),
            status=301,
            body=b"<html><body><p>redir</p></body></html>",
            headers={},
        )
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(responses),
    )

    eng = WXPathEngine(allow_redirects=True)
    results = await _collect_async(eng.run(f"url('{target_url}')", max_depth=0))

    assert len(results) == 1
    assert getattr(results[0], "base_url", None) == target_url


@pytest.mark.asyncio
async def test_engine_allow_redirects_false_drops_3xx(monkeypatch):
    """When allow_redirects=False, 3xx responses are filtered out."""
    target_url = "http://redirect.test/"
    responses = {
        target_url: Response(
            request=Request(target_url),
            status=302,
            body=b"<html><body><p>redir</p></body></html>",
            headers={},
        )
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(responses),
    )

    eng = WXPathEngine(allow_redirects=False)
    results = await _collect_async(eng.run(f"url('{target_url}')", max_depth=0))

    assert results == []


def test_engine_run__infinite_crawl__query__max_depth_1(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a.html': b"<html><body><a href='a1.html'>L2</a></body></html>",
        'http://test/b.html': b"<html><body><a href='b1.html'>L2</a></body></html>",
        'http://test/a1.html': b"<html><body><a href='a2.html'>L3</a></body></html>",
        'http://test/b1.html': b"<html><body><a href='b2.html'>L3</a></body></html>",
    }
    
    expr = "url('http://test/')///url(//@href)//a/@href"
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=1)
        )
    )

    assert len(results) == 2
    assert results == [
        'a1.html',
        'b1.html',
    ]


# # TODO: refactor with fixtures
def test_engine_run__crawl__inf_crawl__query__max_depth_2(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a.html': b"<html><body><a href='a1.html'>L2</a></body></html>",
        'http://test/b.html': b"<html><body><a href='b1.html'>L2</a></body></html>",
        'http://test/a1.html': b"<html><body><a href='a2.html'>L3</a></body></html>",
        'http://test/b1.html': b"<html><body><a href='b2.html'>L3</a></body></html>",
    }
    expr = "url('http://test/')///url(//@href)//a/@href"
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )
    assert len(results) == 4
    assert results == [
        'a1.html',
        'b1.html',
        'a2.html',
        'b2.html',
    ]


def test_engine_run__crawl__inf_crawl__query__dupe_link__max_depth_2(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
              <a href="a.html">A dupe</a>
            </body></html>
        """,
        'http://test/a.html': b"<html><body><a href='a1.html'>L2</a></body></html>",
        'http://test/b.html': b"<html><body><a href='b1.html'>L2</a></body></html>",
        'http://test/a1.html': b"<html><body><a href='a2.html'>L3</a></body></html>",
        'http://test/b1.html': b"<html><body><a href='b2.html'>L3</a></body></html>",
    }
    expr = "url('http://test/')///url(//@href)//a/@href"
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )
    assert len(results) == 4
    assert results == [
        'a1.html',
        'b1.html',
        'a2.html',
        'b2.html',
    ]


def test_engine_run__inf_crawl__xpath_map__max_depth_2(monkeypatch):
    pages = {
        'http://test/': b"""
            <html>
                <body>
                    <a href='a.html'>A</a>
                    <a href='b.html'>B</a>
                </body>
            </html>""",
        'http://test/a.html': b"<html><body><a href='a1.html'>A1</a></body></html>",
        'http://test/b.html': b"<html><body><a href='b1.html'>B1</a></body></html>",
        'http://test/a1.html': b"<html><body><a href='a2.html'>A2</a></body></html>",
        'http://test/b1.html': b"<html><body><a href='b2.html'>B2</a></body></html>",
    }
    
    expr = """
        url('http://test/')
            ///url(//@href)
                /map { 'link_text': string(//a/text()) }
    """
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )

    results = [dict(r.items()) for r in results]

    assert len(results) == 4
    assert results == [
        {'link_text': 'A1'},
        {'link_text': 'B1'},
        {'link_text': 'A2'},
        {'link_text': 'B2'},
    ]


def test_engine_run__xpath_fn_map_frag__crawl(monkeypatch):
    pages = {
        'http://test/1': b"""
            <html><body></body></html>""",
        'http://test/2': b"""
            <html><body></body></html>""",
        'http://test/3': b"""
            <html><body></body></html>""",
    }
    expr = "(1 to 3) ! ('http://test/' || .) ! url(.)"
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )
    assert len(results) == 3
    assert set(r.base_url for r in results) == {
        'http://test/1',
        'http://test/2',
        'http://test/3',
    }


# NOTE: I'm considering removing the wxpath expr equality of
# ///main//a/url(@href) and url(//main//a/@href)
def test_engine_run___crawl_inf_crawl_with_filter(monkeypatch):
    pages = {
        'http://test/': b"""
            <html><body>
              <main><a href="a.html">A</a></main>
              <a href="b.html">B</a>
            </body></html>
        """,
        'http://test/a.html': b"<html><body><main><a href='a1.html'>L2</a></main></body></html>",
        'http://test/b.html': b"<html><body><main><a href='b1.html'>L2</a></main></body></html>",
        'http://test/a1.html': b"<html><body><a href='a2.html'>L3</a></body></html>",
        'http://test/b1.html': b"<html><body><a href='b2.html'>L3</a></body></html>",
    }
    expr = "url('http://test/')///url(//main/a/@href)"
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )
    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(expr, max_depth=2)
        )
    )
    assert len(results) == 2
    assert [e.get('depth') for e in results if e.base_url == 'http://test/a.html'] == ['1']
    assert [e.get('depth') for e in results if e.base_url == 'http://test/a1.html'] == ['2']
    assert [e.base_url for e in results] == [
        'http://test/a.html',
        'http://test/a1.html'
    ]

# -----------------------------
# Test: infinite crawl with max depth
# -----------------------------
@pytest.mark.asyncio
async def test_engine_infinite_crawl_max_depth(monkeypatch):
    pages = {
        "http://root/": b"<html><a href='a.html'>A</a><a href='b.html'>B</a></html>",
        "http://root/a.html": b"<html></html>",
        "http://root/b.html": b"<html></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )

    eng = WXPathEngine(concurrency=2)
    results = await _collect_async(eng.run("url('http://root/')///url(//@href)", max_depth=1))

    urls = [r.base_url for r in results]
    assert "http://root/a.html" in urls
    assert "http://root/b.html" in urls


# -----------------------------
# Test: engine does not hang on duplicate URLs
# -----------------------------
@pytest.mark.asyncio
async def test_engine_deduplicates_urls(monkeypatch):
    pages = {
        "http://root/": b"<html><a href='a.html'>A</a><a href='a.html'>A dup</a></html>",
        "http://root/a.html": b"<html></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )

    eng = WXPathEngine(concurrency=2)
    results = await _collect_async(eng.run("url('http://root/')///url(//@href)", max_depth=1))

    urls = [r.base_url for r in results]
    # Only one instance of the duplicate URL should be returned
    assert urls.count("http://root/a.html") == 1


# -----------------------------
# Test: yield_errors option
# -----------------------------
@pytest.mark.asyncio
async def test_yield_errors_network_error(monkeypatch):
    """Test that network errors are yielded when yield_errors=True."""
    target_url = "http://error.test/"
    error = ConnectionError("Connection refused")
    
    responses = {}
    error_responses = {target_url: error}
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(
            responses_by_url=responses,
            error_responses=error_responses
        ),
    )

    eng = WXPathEngine(yield_errors=True)
    results = await _collect_async(
        eng.run(f"url('{target_url}')", max_depth=0)
    )

    assert len(results) == 1
    assert isinstance(results[0], dict)
    assert results[0]["__type__"] == "error"
    assert results[0]["url"] == target_url
    assert results[0]["reason"] == "network_error"
    assert "exception" in results[0]
    assert str(error) in results[0]["exception"]


@pytest.mark.asyncio
async def test_yield_errors_network_error_disabled(monkeypatch):
    """Test that network errors are NOT yielded when yield_errors=False."""
    target_url = "http://error.test/"
    error = ConnectionError("Connection refused")
    
    responses = {}
    error_responses = {target_url: error}
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(
            responses_by_url=responses,
            error_responses=error_responses
        ),
    )

    eng = WXPathEngine(yield_errors=False)
    results = await _collect_async(
        eng.run(f"url('{target_url}')", max_depth=0)
    )

    # Should yield nothing when errors are not yielded
    assert len(results) == 0


@pytest.mark.asyncio
async def test_yield_errors_bad_status(monkeypatch):
    """Test that bad status codes are yielded when yield_errors=True."""
    target_url = "http://badstatus.test/"
    
    responses = {
        target_url: Response(
            request=Request(target_url),
            status=404,
            body=b"<html><body>Not Found</body></html>",
            headers={},
        )
    }
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(responses_by_url=responses),
    )

    eng = WXPathEngine(allowed_response_codes={200}, yield_errors=True)
    results = await _collect_async(
        eng.run(f"url('{target_url}')", max_depth=0)
    )

    assert len(results) == 1
    assert isinstance(results[0], dict)
    assert results[0]["__type__"] == "error"
    assert results[0]["url"] == target_url
    assert results[0]["reason"] == "bad_status"
    assert results[0]["status"] == 404
    assert "body" in results[0]


@pytest.mark.asyncio
async def test_yield_errors_bad_status_empty_body(monkeypatch):
    """Test that empty body responses are yielded when yield_errors=True."""
    target_url = "http://emptybody.test/"
    
    responses = {
        target_url: Response(
            request=Request(target_url),
            status=200,
            body=b"",  # Empty body
            headers={},
        )
    }
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(responses_by_url=responses),
    )

    eng = WXPathEngine(yield_errors=True)
    results = await _collect_async(
        eng.run(f"url('{target_url}')", max_depth=0)
    )

    assert len(results) == 1
    assert isinstance(results[0], dict)
    assert results[0]["__type__"] == "error"
    assert results[0]["url"] == target_url
    assert results[0]["reason"] == "bad_status"
    assert results[0]["status"] == 200


@pytest.mark.asyncio
async def test_yield_errors_unexpected_response(monkeypatch):
    """Test that unexpected responses are yielded when yield_errors=True."""
    expected_url = "http://expected.test/"
    unexpected_url = "http://unexpected.test/"
    
    # Normal response for expected URL
    responses = {
        expected_url: Response(
            request=Request(expected_url),
            status=200,
            body=b"<html><body>OK</body></html>",
            headers={},
        )
    }
    
    # Unexpected response (URL not in inflight dict - never submitted)
    # This will be yielded by the crawler before the expected response
    unexpected_responses = [
        Response(
            request=Request(unexpected_url),
            status=200,
            body=b"<html><body>Unexpected</body></html>",
            headers={},
        )
    ]
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(
            responses_by_url=responses,
            unexpected_responses=unexpected_responses
        ),
    )

    eng = WXPathEngine(yield_errors=True)
    # Submit a request for expected_url, but crawler will first yield unexpected response
    results = await _collect_async(
        eng.run(f"url('{expected_url}')", max_depth=0)
    )

    # Should get both the unexpected error and the normal result
    assert len(results) >= 1
    
    # Find the unexpected_response error
    error_results = [r for r in results if isinstance(r, dict) and r.get("__type__") == "error"]
    unexpected_errors = [
        r for r in error_results 
        if r.get("reason") == "unexpected_response"
    ]
    assert len(unexpected_errors) >= 1
    
    error_result = unexpected_errors[0]
    assert error_result["url"] == unexpected_url
    assert error_result["reason"] == "unexpected_response"
    assert "body" in error_result


@pytest.mark.asyncio
async def test_yield_errors_mixed_success_and_errors(monkeypatch):
    """Test that both successful results and errors are yielded when yield_errors=True."""
    root_url = "http://root.test/"
    success_url = "http://success.test/"
    error_url = "http://error.test/"
    
    responses = {
        root_url: Response(
            request=Request(root_url),
            status=200,
            body=f"""<html><body><a href="{success_url}">Success</a><a href="{error_url}">Error</a>
            </body></html>""".encode(),
            headers={},
        ),
        success_url: Response(
            request=Request(success_url),
            status=200,
            body=b"<html><body>Success</body></html>",
            headers={},
        )
    }
    
    error_responses = {
        error_url: ConnectionError("Network error")
    }
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(
            responses_by_url=responses,
            error_responses=error_responses
        ),
    )

    eng = WXPathEngine(yield_errors=True)
    
    # Create expression that will crawl root, then follow links to both success and error URLs
    expr = f"url('{root_url}')//url(//a/@href)"
    results = await _collect_async(
        eng.run(expr, max_depth=1)
    )

    # Should have at least one success result and one error
    assert len(results) >= 2
    
    # Check for success result (HTML element)
    success_results = [r for r in results if not isinstance(r, dict)]
    assert len(success_results) >= 1
    
    # Check for error result
    error_results = [r for r in results if isinstance(r, dict) and r.get("__type__") == "error"]
    assert len(error_results) >= 1
    
    # Verify error details
    error_result = error_results[0]
    assert error_result["reason"] == "network_error"
    assert error_result["url"] == error_url


@pytest.mark.asyncio
async def test_yield_errors_default_false(monkeypatch):
    """Test that yield_errors defaults to False (errors not yielded)."""
    target_url = "http://error.test/"
    error = ConnectionError("Connection refused")
    
    responses = {}
    error_responses = {target_url: error}
    
    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawlerWithErrors(
            responses_by_url=responses,
            error_responses=error_responses
        ),
    )

    eng = WXPathEngine()
    # Don't pass yield_errors, should default to False
    results = await _collect_async(
        eng.run(f"url('{target_url}')", max_depth=0)
    )

    # Should yield nothing when errors are not yielded (default)
    assert len(results) == 0


@pytest.mark.asyncio
async def test_engine_progress_interface():
    """Test that the engine correctly uses a custom ProgressBarInterface."""
    
    class MockProgressBar:
        """Mock progress bar implementing ProgressBarInterface."""
        def __init__(self):
            self.total = 0
            self.progress = 0
            self.update_calls = 0
            self.refresh_calls = 0
            self.postfix_calls = []
            self.closed = False
        
        def update(self, n: int = 1) -> None:
            self.progress += n
            self.update_calls += 1
        
        def refresh(self) -> None:
            self.refresh_calls += 1
        
        def set_postfix(self, **kwargs) -> None:
            self.postfix_calls.append(kwargs)
        
        def close(self) -> None:
            self.closed = True
    
    # Create a simple crawl scenario
    html = b"""
    <html>
        <body>
            <a href="http://page2.com">Link</a>
            <p>Result 1</p>
        </body>
    </html>
    """
    
    responses = {
        "http://root.com": Response(
            request=Request("http://root.com"),
            status=200,
            body=html,
            error=None,
        ),
        "http://page2.com": Response(
            request=Request("http://page2.com"),
            status=200,
            body=b"<html><body><p>Result 2</p></body></html>",
            error=None,
        ),
    }
    
    crawler = MockCrawlerWithErrors(responses)
    eng = WXPathEngine(crawler=crawler)
    pbar = MockProgressBar()
    
    # Run with custom progress bar
    results = await _collect_async(
        eng.run("url('http://root.com')//url(//@href)//p/text()", max_depth=1, progress=pbar)
    )
    
    # Verify results
    assert len(results) == 1
    assert str(results[0]) == "Result 2"
    
    # Verify progress bar was used correctly
    assert pbar.total == 2, "Engine should increment total when enqueueing URLs"
    assert pbar.update_calls == 2, "Engine should call update() per response"
    assert pbar.closed, "Engine should call close() at the end"
    assert pbar.postfix_calls == [{"yielded": 1, "depth": 1}]


# --------------------------------------------------------------------------- #
# Test: Pre-parsed AST Input Tests
# --------------------------------------------------------------------------- #

def test_engine_run__accepts_preparsed_segments(monkeypatch):
    """engine.run() should accept pre-parsed Segments AST directly."""
    from wxpath.core.parser import Segments, parse

    pages = {
        "http://test/": b"<html><body><p>Hello</p></body></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )

    # Pre-parse the expression
    expr_str = "url('http://test/')"
    preparsed = parse(expr_str)
    assert isinstance(preparsed, Segments)

    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(preparsed, max_depth=2)
        )
    )

    assert len(results) == 1
    root = results[0]
    assert root.get("depth") == "0"
    assert root.base_url == "http://test/"


def test_engine_run__accepts_preparsed_segments_with_xpath(monkeypatch):
    """engine.run() should accept pre-parsed Segments with xpath extraction."""
    from wxpath.core.parser import parse

    pages = {
        "http://test/": b"<html><body><p>Hello World</p></body></html>",
    }

    monkeypatch.setattr(
        engine,
        "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )

    # Pre-parse the expression
    expr_str = "url('http://test/')//p/text()"
    preparsed = parse(expr_str)

    eng = engine.WXPathEngine()
    results = asyncio.run(
        _collect_async(
            eng.run(preparsed, max_depth=1)
        )
    )

    assert len(results) == 1
    assert results[0] == "Hello World"


def test_engine_run__accepts_preparsed_xpath_raises_without_url(monkeypatch):
    """engine.run() should raise ValueError for pure Xpath without url() context."""
    from wxpath.core.parser import Xpath

    # Pure xpath without url() - no document to query
    preparsed = Xpath("//a/@href")

    eng = engine.WXPathEngine()
    # Pure xpath expressions without url() should raise ValueError
    # because there's no document context to execute the xpath against
    with pytest.raises(ValueError) as excinfo:
        asyncio.run(
            _collect_async(
                eng.run(preparsed, max_depth=1)
            )
        )
    assert "url()" in str(excinfo.value)


def test_engine_run__rejects_invalid_expression_type():
    """engine.run() should raise TypeError for invalid expression types."""
    eng = engine.WXPathEngine()

    with pytest.raises(TypeError) as excinfo:
        asyncio.run(
            _collect_async(
                eng.run(12345, max_depth=1)
            )
        )
    assert "must be a string or parsed AST" in str(excinfo.value)
    assert "int" in str(excinfo.value)


def test_engine_run__rejects_none_expression():
    """engine.run() should raise TypeError for None expression."""
    eng = engine.WXPathEngine()

    with pytest.raises(TypeError) as excinfo:
        asyncio.run(
            _collect_async(
                eng.run(None, max_depth=1)
            )
        )
    assert "must be a string or parsed AST" in str(excinfo.value)
    assert "NoneType" in str(excinfo.value)


# --------------------------------------------------------------------------- #
# Test: BFS / DFS strategy tests
# --------------------------------------------------------------------------- #


def test_engine_default_strategy_is_bfs():
    """WXPathEngine defaults to BFS traversal."""
    eng = WXPathEngine()
    assert eng.strategy is CrawlStrategy.BFS


def test_engine_dfs_reverses_crawl_order(monkeypatch):
    """DFS (LIFO queue) processes last-discovered URLs first.

    Given a root page with links [A, B] discovered in document order,
    BFS yields A then B (FIFO) while DFS yields B then A (LIFO).
    """
    pages = {
        "http://test/": b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        "http://test/a.html": b"<html><body><p>A</p></body></html>",
        "http://test/b.html": b"<html><body><p>B</p></body></html>",
    }

    monkeypatch.setattr(
        engine, "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )

    expr = "url('http://test/')//url(//@href)"

    eng_bfs = WXPathEngine(strategy=CrawlStrategy.BFS)
    bfs_results = asyncio.run(_collect_async(eng_bfs.run(expr, max_depth=1)))

    eng_dfs = WXPathEngine(strategy=CrawlStrategy.DFS)
    dfs_results = asyncio.run(_collect_async(eng_dfs.run(expr, max_depth=1)))

    assert [e.base_url for e in bfs_results] == [
        "http://test/a.html",
        "http://test/b.html",
    ]
    assert [e.base_url for e in dfs_results] == [
        "http://test/b.html",
        "http://test/a.html",
    ]


def test_engine_dfs_deep_crawl_produces_all_results(monkeypatch):
    """DFS yields the same result set as BFS at deeper levels.

    Under concurrency the exact interleaving is influenced by the
    crawler's own response stream, so we verify completeness rather than
    strict ordering for multi-hop expressions.

    Tree structure:
        root --► A --► A1
             └-► B --► B1
    """
    pages = {
        "http://test/": b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        "http://test/a.html": b"""
            <html><body>
              <a href="a1.html">A1</a>
            </body></html>
        """,
        "http://test/b.html": b"""
            <html><body>
              <a href="b1.html">B1</a>
            </body></html>
        """,
        "http://test/a1.html": b"<html><body><p>Leaf A1</p></body></html>",
        "http://test/b1.html": b"<html><body><p>Leaf B1</p></body></html>",
    }

    monkeypatch.setattr(
        engine, "Crawler",
        lambda *a, **k: MockCrawler(*a, pages=pages, **k),
    )

    expr = "url('http://test/')//url(//a/@href)//url(//a/@href)"

    eng_dfs = WXPathEngine(strategy=CrawlStrategy.DFS)
    dfs_results = asyncio.run(
        _collect_async(eng_dfs.run(expr, max_depth=2))
    )

    dfs_urls = sorted(e.base_url for e in dfs_results)

    assert dfs_urls == [
        "http://test/a1.html",
        "http://test/b1.html",
    ]


def test_engine_dfs_submission_order_is_lifo(monkeypatch):
    """DFS uses LIFO queue: last-discovered URLs are submitted first.

    Tree structure:
        root --► A --► A1
             └-► B --► B1

    When root is processed, links are discovered in document order [A, B].
    With a LIFO queue, B is submitted before A.

    Under concurrent fetching (instant mock responses), all depth-1 URLs
    may be submitted before any depth-2 URLs because responses arrive
    instantly and enqueue children while siblings are still pending.
    
    This test verifies the LIFO property at the first hop: B before A.
    """

    pages = {
        "http://test/": b"""
            <html><body>
              <a href="a.html">A</a>
              <a href="b.html">B</a>
            </body></html>
        """,
        "http://test/a.html": b"""
            <html><body>
              <a href="a1.html">A1</a>
            </body></html>
        """,
        "http://test/b.html": b"""
            <html><body>
              <a href="b1.html">B1</a>
            </body></html>
        """,
        "http://test/a1.html": b"<html><body><p>Leaf A1</p></body></html>",
        "http://test/b1.html": b"<html><body><p>Leaf B1</p></body></html>",
    }

    class OrderTrackingCrawler(MockCrawler):
        def __init__(self, pages):
            super().__init__(pages=pages)
            self.submission_order = []

        def submit(self, request):
            self.submission_order.append(request.url)
            super().submit(request)

    mock_crawler_bfs = OrderTrackingCrawler(pages=pages)
    mock_crawler_dfs = OrderTrackingCrawler(pages=pages)

    monkeypatch.setattr(
        engine, "Crawler",
        lambda *a, **k: mock_crawler_bfs,
    )
    eng_bfs = WXPathEngine(strategy=CrawlStrategy.BFS)
    _ = asyncio.run(_collect_async(eng_bfs.run(
        "url('http://test/')//url(//a/@href)//url(//a/@href)", max_depth=2
    )))

    monkeypatch.setattr(
        engine, "Crawler",
        lambda *a, **k: mock_crawler_dfs,
    )
    eng_dfs = WXPathEngine(strategy=CrawlStrategy.DFS)
    _ = asyncio.run(_collect_async(eng_dfs.run(
        "url('http://test/')//url(//a/@href)//url(//a/@href)", max_depth=2
    )))

    bfs_order = mock_crawler_bfs.submission_order
    dfs_order = mock_crawler_dfs.submission_order

    assert bfs_order[0] == "http://test/"
    assert dfs_order[0] == "http://test/"

    bfs_a_idx = bfs_order.index("http://test/a.html")
    bfs_b_idx = bfs_order.index("http://test/b.html")
    dfs_a_idx = dfs_order.index("http://test/a.html")
    dfs_b_idx = dfs_order.index("http://test/b.html")

    assert bfs_a_idx < bfs_b_idx, "BFS should submit A before B (FIFO)"
    assert dfs_b_idx < dfs_a_idx, "DFS should submit B before A (LIFO)"
