"""Public entry points for compiling and executing web expressions."""

import asyncio
from collections.abc import AsyncGenerator, Iterator
from typing import Any

from wxpath.compiler import Plan, compile
from wxpath.core.runtime.engine import WXPathEngine, wxpath_async_blocking_iter
from wxpath.http.client.crawler import PlaywrightCrawler
from wxpath.limits import CrawlLimits


def _prepare(
    expression: str | Plan,
    engine: WXPathEngine | None,
    limits: CrawlLimits | None,
    yield_errors: bool | None,
) -> tuple[Plan, WXPathEngine]:
    plan = compile(expression)
    if engine is not None:
        if limits is not None:
            raise ValueError("Configure limits on the supplied engine")
        if yield_errors is not None and yield_errors != engine.yield_errors:
            raise ValueError("Configure yield_errors on the supplied engine")
        if plan.requires_browser and not isinstance(engine.crawler, PlaywrightCrawler):
            raise ValueError("Pagination requires a PlaywrightCrawler")
    else:
        crawler = PlaywrightCrawler() if plan.requires_browser else None
        engine = WXPathEngine(crawler=crawler, limits=limits, yield_errors=bool(yield_errors))
    return plan, engine


def stream(
    expression: str | Plan,
    *,
    max_depth: int = 1,
    engine: WXPathEngine | None = None,
    limits: CrawlLimits | None = None,
    yield_errors: bool | None = None,
) -> Iterator[Any]:
    """Iterate over rows synchronously. Use astream inside an active event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("Use wxpath.astream inside an active event loop")
    plan, engine = _prepare(expression, engine, limits, yield_errors)
    return wxpath_async_blocking_iter(plan.segments, max_depth=plan.depth(max_depth), engine=engine)


def query(
    expression: str | Plan,
    *,
    max_depth: int = 1,
    engine: WXPathEngine | None = None,
    limits: CrawlLimits | None = None,
    yield_errors: bool | None = None,
) -> list[Any]:
    """Collect rows in memory. Use stream for large or open-ended crawls."""
    return list(stream(
        expression, max_depth=max_depth, engine=engine, limits=limits, yield_errors=yield_errors
    ))


def astream(
    expression: str | Plan,
    *,
    max_depth: int = 1,
    engine: WXPathEngine | None = None,
    limits: CrawlLimits | None = None,
    yield_errors: bool | None = None,
) -> AsyncGenerator[Any, None]:
    """Return an async generator. Close it explicitly when stopping early."""
    plan, engine = _prepare(expression, engine, limits, yield_errors)
    return engine.run(plan.segments, max_depth=plan.depth(max_depth))
