import asyncio
import contextlib
import inspect
import time
from collections import deque
from typing import Any, AsyncGenerator, Callable, Iterable, Iterator

from lxml.html import HtmlElement
from tqdm import tqdm

from wxpath import patches  # noqa: F401
from wxpath.core import parser
from wxpath.core.exceptions import XPathEvaluationError
from wxpath.core.models import (
    CrawlIntent,
    CrawlStrategy,
    CrawlTask,
    DataIntent,
    Intent,
    ProcessIntent,
)
from wxpath.core.ops import get_operator
from wxpath.core.parser import Binary, Click, Pages, Paginate, Segments, Url, Xpath
from wxpath.core.runtime.helpers import parse_html
from wxpath.core.runtime.progress import ProgressBarInterface
from wxpath.hooks.registry import FetchContext, get_hooks
from wxpath.http.client.crawler import Crawler, PlaywrightCrawler
from wxpath.http.client.request import Pagination, Request
from wxpath.http.client.response import Response
from wxpath.limits import CrawlLimits, ResponseTooLarge, RunStats
from wxpath.util.logging import get_logger

log = get_logger(__name__)


async def _call_hook(method: Callable, *args: Any) -> Any:
    if inspect.iscoroutinefunction(method):
        return await method(*args)
    return method(*args)


class HookedEngineBase:
    """Common hook invocation helpers shared by engine variants."""

    async def post_fetch_hooks(self, body: bytes | str, task: CrawlTask) -> bytes | str | None:
        """Run registered `post_fetch` hooks over a fetched response body.

        Hooks may be synchronous or asynchronous and can transform or drop the
        response payload entirely.

        Args:
            body: Raw response body bytes from the crawler.
            task: The `CrawlTask` that produced the response.

        Returns:
            The transformed body, or `None` if any hook chooses to drop it.
        """
        for hook in get_hooks():
            method = getattr(hook, "post_fetch", None)
            if method is not None:
                ctx = FetchContext(task.url, task.backlink, task.depth, task.segments)
                body = await _call_hook(method, ctx, body)
            if not body:
                log.debug(f"hook {type(hook).__name__} dropped {task.url}")
                break
        return body
    
    async def post_parse_hooks(
        self, elem: HtmlElement | None, task: CrawlTask
    ) -> HtmlElement | None:
        """Run registered `post_parse` hooks on a parsed DOM element.

        Args:
            elem: Parsed `lxml` element to process.
            task: The originating `CrawlTask`.

        Returns:
            The transformed element, or `None` if a hook drops the branch.
        """
        for hook in get_hooks():
            method = getattr(hook, "post_parse", None)
            if method is not None:
                ctx = FetchContext(task.url, task.backlink, task.depth, task.segments)
                elem = await _call_hook(method, ctx, elem)
            if elem is None:
                log.debug(f"hook {type(hook).__name__} dropped {task.url}")
                break
        return elem
    
    async def post_extract_hooks(self, value: Any) -> Any | None:
        """Run registered `post_extract` hooks on extracted values.

        Args:
            value: The extracted datum to post-process.

        Returns:
            The transformed value, or `None` if a hook drops it.
        """
        for hook in get_hooks():
            method = getattr(hook, "post_extract", None)
            if method is not None:
                value = await _call_hook(method, value)
            if value is None:
                log.debug(f"hook {type(hook).__name__} dropped value")
                break
        return value


class WXPathEngine(HookedEngineBase):
    """Main class for executing wxpath expressions.

    The core pattern is to build a crawl_queue of CrawlTasks that are crawled and
    processed according to the chosen :class:`CrawlStrategy`.  With
    ``CrawlStrategy.BFS`` (the default) the crawl_queue is FIFO, yielding
    breadth-first traversal.  ``CrawlStrategy.DFS`` switches to a LIFO
    crawl_queue so that the most recently discovered URLs are fetched first,
    giving depth-first behaviour.

    Args:
        crawler: Crawler instance to use for HTTP requests.
        concurrency: Number of concurrent fetches at the Crawler level.
        per_host: Number of concurrent fetches per host.
        respect_robots: Whether to respect robots.txt directives.
        allowed_response_codes: Set of allowed HTTP response codes. Defaults
            to ``{200}``. Responses may still be filtered and dropped.
        allow_redirects: Whether to follow HTTP redirects. Defaults to ``True``.
        strategy: Traversal order for the crawl frontier.  Defaults to
            ``CrawlStrategy.BFS``.
    """
    def __init__(
            self, 
            crawler: Crawler | None = None,
            concurrency: int = 16, 
            per_host: int = 8,
            respect_robots: bool | None = None,
            allowed_response_codes: set[int] = None,
            allow_redirects: bool = True,
            yield_errors: bool = False,
            strategy: CrawlStrategy = CrawlStrategy.BFS,
            limits: CrawlLimits | None = None,
        ):
        self.limits = limits or CrawlLimits()
        self.stats = RunStats()
        self._running = False
        self.seen_urls: set[str] = set()
        self.crawler = crawler or Crawler(
            concurrency=concurrency, 
            per_host=per_host,
            respect_robots=respect_robots
        )
        self.allowed_response_codes = allowed_response_codes or {200}
        self.allow_redirects = allow_redirects
        if allow_redirects:
            self.allowed_response_codes |= {301, 302, 303, 307, 308}
        self.yield_errors = yield_errors
        self.strategy = strategy

    def _get_max_depth(self, bin_or_segs: Binary | Segments, max_depth: int) -> int:
        """Use an explicit seed depth when present, including zero."""
        depth = parser.inline_depth(bin_or_segs)
        return max_depth if depth is None else int(depth)

    async def run(
        self,
        expression: str | Segments | Binary | Xpath,
        max_depth: int,
        progress: bool | ProgressBarInterface = False,
        yield_errors: bool | None = None,
    ) -> AsyncGenerator[Any, None]:
        """Stream one independent crawl, closing workers when any budget expires."""
        if self._running:
            raise RuntimeError("This engine already has an active crawl")
        self._running = True
        self.stats = stats = RunStats()
        self.seen_urls.clear()
        start = time.monotonic()
        duration = self.limits.max_duration
        stream = self._execute(expression, max_depth, progress, yield_errors)
        try:
            async with contextlib.aclosing(stream):
                while True:
                    try:
                        if duration is None:
                            row = await anext(stream)
                        else:
                            remaining = duration - (time.monotonic() - start)
                            if remaining <= 0:
                                stats.stop_reason = "max_duration"
                                break
                            row = await asyncio.wait_for(anext(stream), remaining)
                    except StopAsyncIteration:
                        stats.stop_reason = stats.stop_reason or "exhausted"
                        break
                    except asyncio.TimeoutError:
                        if duration is None or time.monotonic() - start < duration:
                            raise
                        stats.stop_reason = "max_duration"
                        break
                    if _is_error(row):
                        yield row
                        continue
                    stats.results += 1
                    if stats.results == self.limits.max_results:
                        stats.stop_reason = "max_results"
                        await stream.aclose()
                        yield row
                        break
                    yield row
        except (GeneratorExit, asyncio.CancelledError):
            stats.stop_reason = stats.stop_reason or "cancelled"
            raise
        except Exception:
            stats.stop_reason = "error"
            raise
        finally:
            stats.elapsed = time.monotonic() - start
            self._running = False

    async def _execute(
            self, 
            expression: str | Segments | Binary | Xpath, 
            max_depth: int, 
            progress: bool | ProgressBarInterface = False,
            yield_errors: bool | None = None,
        ) -> AsyncGenerator[Any, None]:
        """Execute a wxpath expression concurrently and yield results.

        Builds and drives a crawl pipeline (BFS or DFS, depending on
        ``self.strategy``) that honors robots rules, throttling, and hook
        callbacks while walking the web graph.

        NOTES ON max_depth:
        If depth is provided in the expression, it will be used to limit the depth of the
        crawl. If depth is provided in the expression and max_depth is provided as an argument
        to `run`, the inline depth in the expression will take precedence.

        Currently, max_depth control flow logic is detected and executed in the
        engine. In the future, the operation handlers (ops.py) could be responsible for 
        detecting max_depth, and sending a terminal intent to the engine. It's also possible 
        that the depth terminals are relative to the current depth (i.e. `url(//xpath, depth=2)`
        implies crawling only the next 2 levels). This is not yet supported.

        Args:
            expression: WXPath expression string or pre-parsed AST (Segments, Binary, 
                or Xpath node). Pre-parsed ASTs are useful for programmatic generation
                (e.g., from WSQL or other compilers).
            max_depth: Maximum crawl depth to follow for url hops.
            progress: If True, use tqdm (CLI). If a ProgressBarInterface instance,
                use it. If False, no progress bar.

        Yields:
            Extracted values produced by the expression (HTML elements or
            wxpath-specific value types).
        """
        # Accept either a string expression or a pre-parsed AST
        if isinstance(expression, str):
            bin_or_segs = parser.parse(expression)
        elif isinstance(expression, (list, Binary)):
            bin_or_segs = expression
        elif isinstance(expression, Xpath):
            # Wrap bare Xpath in Segments for consistent pipeline handling
            bin_or_segs = Segments([expression])
        else:
            raise TypeError(
                f"expression must be a string or parsed AST (Segments, Binary, Xpath), "
                f"got {type(expression).__name__}: {expression!r}"
            )

        max_depth = self._get_max_depth(bin_or_segs, max_depth)

        if isinstance(bin_or_segs, list):
            for index, segment in enumerate(bin_or_segs):
                if not isinstance(segment, Paginate):
                    continue
                if index == 0 or not isinstance(bin_or_segs[index - 1], Url):
                    raise ValueError("wx:paginate must directly follow url()")
                if not isinstance(self.crawler, PlaywrightCrawler):
                    raise ValueError("wx:paginate requires a PlaywrightCrawler")
                if (
                    len(segment.args) not in (2, 3)
                    or not isinstance(segment.args[0], Xpath)
                    or not isinstance(segment.args[1], Click)
                ):
                    raise ValueError("wx:paginate requires an XPath and a click XPath")
                if len(segment.args) == 3 and not isinstance(segment.args[2], Pages):
                    raise ValueError("wx:paginate pages must be an integer")

        # Only this loop touches discovered URLs. Workers use the crawler's own queues.
        crawl_queue: deque[CrawlTask] = deque()
        take_next = crawl_queue.pop if self.strategy is CrawlStrategy.DFS else crawl_queue.popleft
        inflight: dict[str, CrawlTask] = {}
        yield_errors = self.yield_errors if yield_errors is None else yield_errors
        pbar = self._get_progress_bar(progress)

        async with self.crawler as crawler, contextlib.AsyncExitStack() as cleanup:
            if pbar is not None:
                cleanup.callback(pbar.close)

            # The dummy task puts the seed URLs on the same queue as discovered links.
            seed = CrawlTask(elem=None, url=None, segments=bin_or_segs, depth=-1)
            for output in self._process_pipeline(
                seed, None, max_depth, crawl_queue, pbar, yield_errors
            ):
                yield await self._output(output)

            if not crawl_queue:
                return

            responses = aiter(crawler)
            while crawl_queue or inflight:
                while crawl_queue:
                    if len(inflight) == self.limits.max_pending:
                        break
                    # A pagination click may have spent the last request in the meantime.
                    if self.stats.requests == self.limits.max_requests:
                        self.stats.stop_reason = "max_requests"
                        crawl_queue.clear()
                        break
                    task = take_next()
                    self.stats.requests += 1
                    inflight[task.url] = task
                    self.stats.peak_pending = max(self.stats.peak_pending, len(inflight))
                    crawler.submit(Request(
                        task.url, max_retries=0, pagination=_pagination(task.segments),
                        meta={"limits": self.limits, "stats": self.stats},
                    ))

                if not inflight:
                    break
                try:
                    resp = await anext(responses)
                except StopAsyncIteration:
                    break
                if pbar is not None:
                    pbar.update(1)
                    pbar.refresh()

                if not resp.terminal:
                    self.stats.responses += 1
                url = resp.request.url
                task = inflight.pop(url, None) if resp.complete else inflight.get(url)
                if task is not None and resp.terminal:
                    continue

                error = self._response_error(resp, task)
                if error is not None:
                    self.stats.errors += 1
                    if yield_errors:
                        yield error
                    continue

                body = await self.post_fetch_hooks(resp.body, task)
                if not body:
                    continue
                elem = parse_html(
                    body, base_url=resp.page_url or task.url, backlink=task.backlink,
                    depth=task.depth, response=resp,
                )
                elem = await self.post_parse_hooks(elem, task)
                if elem is None:
                    continue

                for output in self._process_pipeline(
                    task, elem, max_depth, crawl_queue, pbar, yield_errors
                ):
                    if pbar is not None and not _is_error(output):
                        pbar.set_postfix(yielded=self.stats.results + 1, depth=task.depth)
                    yield await self._output(output)

    async def _output(self, value: Any) -> Any:
        if _is_error(value):
            return value
        return await self.post_extract_hooks(value)

    def _response_error(self, resp: Response, task: CrawlTask | None) -> dict | None:
        url = resp.request.url
        if task is None:
            log.warning(f"Got unexpected response from {url}")
            reason = "unexpected_response"
        else:
            url = resp.page_url or url
            limit = self.limits.max_response_bytes
            if limit and not resp.error:
                body = resp.body.encode() if isinstance(resp.body, str) else resp.body
                if body and len(body) > limit:
                    resp.error = ResponseTooLarge("Response exceeds max_response_bytes")
                    resp.body = b""

            if resp.error:
                log.warning(f"Got error from {resp.request.url}: {resp.error}")
                reason = "network_error"
                if isinstance(resp.error, ResponseTooLarge):
                    reason = "response_too_large"
                elif isinstance(resp.error, asyncio.TimeoutError):
                    reason = "timeout"
            elif resp.status not in self.allowed_response_codes or not resp.body:
                log.warning(f"Got HTTP {resp.status} or empty response from {url}")
                reason = "bad_status"
            else:
                return None

        error = {
            "__type__": "error", "url": url, "reason": reason,
            "status": resp.status, "body": resp.body,
        }
        if task is not None and resp.error:
            error["exception"] = str(resp.error)
        return error

    def _process_pipeline(
        self,
        task: CrawlTask,
        elem: Any,
        max_depth: int,
        crawl_queue: deque[CrawlTask],
        pbar: ProgressBarInterface | None,
        yield_errors: bool,
    ) -> Iterator[Any]:
        """Evaluate a single page or the initial seed.

        Process local intents in order and leave discovered URLs on the shared
        crawl queue for the next round of submissions.

        Args:
            task: The originating crawl task for this branch.
            elem: Current DOM element (or extracted value) being processed.
            max_depth: Maximum permitted crawl depth.
            crawl_queue: Shared crawl queue for enqueuing downstream URLs.

        Yields:
            object: Extracted values or processed elements as produced by operators.
        """
        if not task.segments and elem is not None:
            yield elem
            return

        page_url = getattr(elem, "base_url", None) or task.url
        mini_queue = deque([(elem, task.segments)])
        while mini_queue:
            elem, segments = mini_queue.popleft()
            intents = _operator_intents(elem, segments, task.depth)
            if yield_errors:
                intents = _safe_iterator(intents)

            for intent in intents:
                if _is_error(intent):
                    self.stats.errors += 1
                    yield {**intent, "url": page_url}
                elif isinstance(intent, DataIntent):
                    yield intent.get_value()
                elif isinstance(intent, ProcessIntent):
                    mini_queue.append((intent.elem, intent.next_segments))
                elif isinstance(intent, CrawlIntent):
                    if task.depth + 1 > max_depth or intent.url in self.seen_urls:
                        continue
                    if not self.limits.allows(intent.url):
                        self.stats.skipped_domains += 1
                        continue
                    cap = self.limits.max_requests
                    if cap and len(self.seen_urls) >= cap:
                        self.stats.stop_reason = "max_requests"
                        continue
                    self.seen_urls.add(intent.url)
                    log.debug(f"Depth: {task.depth + 1}; Enqueuing {intent.url}")
                    crawl_queue.append(CrawlTask(
                        elem=None, url=intent.url, segments=intent.next_segments,
                        depth=task.depth + 1, backlink=task.url,
                    ))
                    if pbar is not None:
                        pbar.total += 1
                        pbar.refresh()

    def _get_progress_bar(
        self, progress: bool | ProgressBarInterface
    ) -> ProgressBarInterface | None:
        if progress is True:
            return tqdm(total=0)
        return None if progress is False else progress


def _pagination(segments: list) -> Pagination | None:
    if not segments or not isinstance(segments[0], Paginate):
        return None
    _, click, *pages = segments[0].args
    return Pagination(click.value, pages[0].value) if pages else Pagination(click.value)


def _is_error(value: Any) -> bool:
    return isinstance(value, dict) and value.get("__type__") == "error"


def _operator_intents(elem: Any, segments: Binary | Segments, depth: int) -> Iterator[Intent]:
    operator = get_operator(segments if isinstance(segments, Binary) else segments[0])
    yield from operator(elem, segments, depth)


def _safe_iterator(iterable: Iterable[Any]) -> Iterator[Any]:
    """Report an operator failure once and leave other branches free to run."""
    try:
        yield from iterable
    except Exception as exc:
        xpath_error = isinstance(exc, XPathEvaluationError)
        yield {
            "__type__": "error",
            "reason": "xpath_evaluation_error" if xpath_error else "iterator_error",
            "exception": str(exc),
        }


def wxpath_async(path_expr: str | Segments | Binary,
                 max_depth: int,
                 progress: bool = False,
                 engine: WXPathEngine | None = None,
                 yield_errors: bool = False,
                 strategy: CrawlStrategy = CrawlStrategy.BFS,
                 ) -> AsyncGenerator[Any, None]:
    if engine is None:
        engine = WXPathEngine(yield_errors=yield_errors, strategy=strategy)
    return engine.run(path_expr, max_depth, progress=progress)


##### ASYNC IN SYNC #####
def wxpath_async_blocking_iter(
    path_expr: str | Segments | Binary,
    max_depth: int = 1,
    progress: bool = False,
    engine: WXPathEngine | None = None,
    yield_errors: bool = False,
    strategy: CrawlStrategy = CrawlStrategy.BFS,
) -> Iterator[Any]:
    """Evaluate a wxpath expression using concurrent crawl traversal.

    Warning:
        Spins up its own event loop therefore this function must **not** be
        invoked from within an active asyncio event loop.

    Args:
        path_expr: A wxpath expression.
        max_depth: Maximum crawl depth. Must be at least the number of
            ``url*`` segments minus one.
        engine: Optional pre-configured WXPathEngine instance.
        strategy: Traversal order for the crawl frontier.

    Yields:
        object: Extracted objects (HtmlElement, WxStr, dict, or other values)
        produced by the expression evaluator.
    """
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    agen = wxpath_async(path_expr, max_depth=max_depth, progress=progress, 
                        engine=engine, yield_errors=yield_errors,
                        strategy=strategy)

    try:
        while True:
            try:
                yield loop.run_until_complete(agen.__anext__())
            except StopAsyncIteration:
                break
    finally:
        try:
            loop.run_until_complete(agen.aclose())
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            loop.close()
            asyncio.set_event_loop(None)


def wxpath_async_blocking(
    path_expr: str,
    max_depth: int = 1,
    progress: bool = False,
    engine: WXPathEngine | None = None,
    yield_errors: bool = False,
    strategy: CrawlStrategy = CrawlStrategy.BFS,
) -> list[Any]:
    return list(wxpath_async_blocking_iter(path_expr, 
                                           max_depth=max_depth, 
                                           progress=progress, 
                                           engine=engine,
                                           yield_errors=yield_errors,
                                           strategy=strategy,
                                           ))
