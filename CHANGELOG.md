## Unreleased

## 0.9.2
- Honor the HTTP charset when parsing HTML so UTF-8 punctuation survives extraction.
- Preserve decoded text and response metadata on pages with trailing comments.
- Return rendered FlareSolverr HTML as text to avoid decoding it twice.

## 0.9.1
- Report failed XPath and operator calls with the page URL when `yield_errors=True`.
  Count each failure once and keep the result budget for data.
- Follow links returned by `distinct-values()`, `data()` and `xs:anyURI()`.
  Treat a single URL string as one link and skip empty links.
- Simplify URL parsing and crawl scheduling, and reuse the WSQL executor in the TUI.

## 0.9.0
- Add query, stream and astream for expressions and reusable plans.
- Expose the wxpath.compiler extension API and offline plan inspection with --explain.
- Select Playwright automatically for click pagination in the new helpers and CLI.
- Close synchronous streams deterministically and share inline depth resolution.

## 0.8.0
- Add optional limits on requests, rows, time, pending work, body size and hosts.
- Expose per-run statistics and stop reasons. Bound the worker response queue.
- Support the same crawl limits in the CLI.

## 0.7.2
- Propagate submission failures immediately and release workers on cancellation.
- Enforce single-fetch timeouts and close browser contexts when navigation fails.
- Avoid accessing detached output panels during TUI shutdown.

## 0.7.1
- Check robots.txt before clicking through to another browser document.
- Forward HTTP headers, proxy settings and TLS verification options.
- Isolate successive crawls and release background tasks when a stream closes.

## 0.7.0
- Add `//wx:paginate(extract, click=..., pages=...)` for browser click pagination.
- Stream each page's extraction results and stop at a missing control, unchanged page, or page limit.
- Add optional headless crawler backends: `PlaywrightCrawler` and `FlareSolverrCrawler`
- Add TUI crawler settings: `crawler_type`, `playwright_stealth`, and `flaresolverr_url`
- Prevent runtime hangs by emitting error responses for DNS failures in crawler workers
- Prevent idle engine hangs when seed processing yields no crawl work
- Make Playwright imports lazy so base installs work without Playwright extras

## 0.1.0
- Initial public release
- Declarative XPath-based crawling
- Async-first engine with streaming results

## 0.2.0
- Introduce `follow=` parameter to `url()` operator

## 0.3.0
- Polite crawling by default
- New Pratt parser
- Add DSL grammar design document

## 0.4.0
- Settings module
- Persistence and caching
- Progress bar

## 0.4.1
- Add `yield_errors` runtime option - return error dicts for failed requests
- Fix cache backend: Redis backend no longer requires SQLite backend

## 0.5.0
- Add `depth` parameter to `url()` operator
- Add two-panel TUI for interactive testing and exporting
  - Settings for concurrency, per-host, respect robots, verify_ssl and headers
  - Persistent crawls with SQLite
  - Export to CSV, JSON
- Extend wxpath DSL with `wx:` functions/macros 
    - e.g. `wx:current-url(), wx:fetch-time(), wx:status-code(), main-article-text(), etc.`
- Add LangChain integration for document loading (RAG)

## 0.6.0
- Add `wx:contains-all()` and `wx:contains-any()` functions (and case-insensitive variants)
- BFS/DFS crawl strategy switch
- Improved error handling and reporting
- License changed to AGPL-3.0
- Improved TUI with WSQL integration, side-by-side panels, draggable divider
