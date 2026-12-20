"""Crawl budget and accounting regressions."""

import pytest

from tests.utils import MockCrawler
from wxpath import CrawlLimits
from wxpath.core.runtime.engine import WXPathEngine

ROOT = 'https://example.test/'
EXPR = f"url('{ROOT}')//url(//a/@href)//li/text()"


def make_engine(**kwargs):
    links = ''.join(f'<a href="/{i}">go</a>' for i in range(20))
    pages = {ROOT: links + '<a href="https://other.test/">other</a>'}
    pages.update({f'{ROOT}{i}': f'<li>{i}</li>' for i in range(20)})
    return WXPathEngine(crawler=MockCrawler(pages=pages), limits=CrawlLimits(**kwargs))


@pytest.mark.asyncio
async def test_backpressure_and_domain_filter():
    engine = make_engine(max_pending=2, allowed_domains={'EXAMPLE.test'})
    assert [int(row) async for row in engine.run(EXPR, 1)] == list(range(20))
    assert engine.stats.peak_pending == 2
    assert engine.stats.requests == engine.stats.responses == 21
    assert engine.stats.results == 20
    assert engine.stats.skipped_domains == 1
    assert engine.stats.stop_reason == 'exhausted'


@pytest.mark.asyncio
@pytest.mark.parametrize('limit,count', [('max_requests', 3), ('max_results', 4)])
async def test_budget_and_reuse(limit, count):
    engine = make_engine(**{limit: 4}, max_pending=1)
    for _ in range(2):
        assert len([row async for row in engine.run(EXPR, 1)]) == count
        assert engine.stats.stop_reason == limit
        assert engine.stats.results == count
        assert engine.stats.elapsed > 0


@pytest.mark.asyncio
async def test_deadline_closes_hanging_crawler():
    class Stalled(MockCrawler):
        def submit(self, request):
            pass

    engine = WXPathEngine(crawler=Stalled(), limits=CrawlLimits(max_duration=0.05))
    assert [row async for row in engine.run(EXPR, 1)] == []
    assert engine.stats.stop_reason == 'max_duration'


@pytest.mark.asyncio
async def test_disallowed_seed_never_submitted():
    engine = make_engine(allowed_domains={'other.test'})
    assert not [row async for row in engine.run(EXPR, 1)]
    assert engine.stats.requests == 0
    assert engine.stats.skipped_domains == 1


@pytest.mark.parametrize('options', [
    {'max_requests': 0}, {'max_duration': float('nan')}, {'max_results': 1.5},
    {'max_response_bytes': -1}, {'max_pending': False}, {'allowed_domains': 'example.test'},
])
def test_invalid_limits(options):
    with pytest.raises(ValueError):
        CrawlLimits(**options)


@pytest.mark.asyncio
async def test_overlap_rejected_and_cancelled_run_closes():
    engine = make_engine()
    first = engine.run(EXPR, 1)
    await anext(first)
    with pytest.raises(RuntimeError, match='active crawl'):
        await anext(engine.run(EXPR, 1))
    await first.aclose()
    assert engine.stats.stop_reason == 'cancelled'
