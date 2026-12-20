# Getting Started

> **Warning:** pre-1.0.0 - APIs and contracts may change.

## Installation

### Basic Installation

```bash
pip install wxpath
```

Requires Python 3.10+.

### Optional Dependencies

For response caching:

```bash
# SQLite backend (good for single-worker crawls)
pip install wxpath[cache-sqlite]

# Redis backend (recommended for concurrent crawls)
pip install wxpath[cache-redis]
```

## Your First Crawl

### Simple Link Extraction

```python
import wxpath

# Extract all links from a page
expr = "url('https://quotes.toscrape.com')//a/@href"

for link in wxpath.stream(expr):
    print(link)
```

### Using Async API

```python
import asyncio
from wxpath import astream

async def main():
    expr = "url('https://quotes.toscrape.com')//a/@href"
    async for item in astream(expr, max_depth=1):
        print(item)

asyncio.run(main())
```

### Plans and limits

```python
import wxpath

expr = "url('https://quotes.toscrape.com')///url(//a/@href)//title/text()"
plan = wxpath.compile(expr)
print(wxpath.explain(plan, max_depth=2))
limits = wxpath.CrawlLimits(max_requests=8, max_results=5, max_pending=2)
titles = wxpath.query(plan, max_depth=2, limits=limits)
```

`query` collects the whole result in memory. For larger jobs, use `stream`
or `astream`. When stopping early, wrap the iterator with `contextlib.closing`
or use `async with contextlib.aclosing(...)` for an async generator.

The three helpers accept strings or plans. They default to one level of
traversal and honor an explicit depth in the seed expression. Set
`yield_errors=True` to receive error rows alongside data. If you pass
`engine=...`, configure limits and error handling on that engine and read
`engine.stats` after the run. Use a separate engine for each concurrent run.
Existing `wxpath_async`, `wxpath_async_blocking` and
`wxpath_async_blocking_iter` calls remain available.

For click pagination the helpers select Playwright automatically. Install
`wxpath[playwright]` and run `python -m playwright install chromium` before
execution. A caller-supplied engine must use a Playwright crawler for clicks.

### Compiler extensions

Code that generates expressions can use the public `wxpath.compiler` module.

```python
from wxpath.compiler import Segments, String, UrlLiteral, Xpath, compile

tree = Segments([UrlLiteral('url', [String('https://example.org/')]), Xpath('//h1')])
plan = compile(tree)
print(plan.steps)
```

Use `parse` for a syntax tree and `compile` to validate built-in operators
and XPath syntax. Each access to `plan.segments` returns a separate copy.
The plan describes the traversal. Evaluation against actual documents still
happens at runtime.

Register custom node types once with `@register(MyNode)`. A handler receives
the current element, remaining segments and depth. It can yield `DataIntent`,
`ProcessIntent` or `CrawlIntent`. Use `evaluate_xpath` to delegate an XPath
step to the built-in handler. Custom nodes must support deep copying.

## Understanding wxpath Expressions

A wxpath expression consists of segments that describe:

1. **What to fetch** - `url(...)` segments
2. **What to follow** - `///url(...)` for recursive crawling
3. **What to extract** - XPath expressions

### Example: Multi-level Crawl

```python
path_expr = """
url('https://quotes.toscrape.com')
  ///url(//a/@href)
    //span[@class='text']/text()
"""

for quote in wxpath.stream(path_expr, max_depth=2):
    print(quote)
```

### Example: Structured Data Extraction

```python
from wxpath.settings import CRAWLER_SETTINGS

# Custom headers for politeness; necessary for some sites (e.g., Wikipedia)
CRAWLER_SETTINGS.headers = {'User-Agent': 'my-app/0.4.0 (contact: you@example.com)'}

path_expr = """
url('https://en.wikipedia.org/wiki/Python_(programming_language)')
  /map{
    'title': (//h1//text())[1] ! normalize-space(.),
    'mainText': //div[contains(@class, 'mw-parser-output')]/string-join(//p) ! normalize-space(.),
    'url': string(base-uri(.))
  }
"""

for item in wxpath.stream(path_expr, max_depth=0):
    print(item)
```

## Configuration

### Custom Headers

Many websites require proper User-Agent headers:

```python
from wxpath.settings import CRAWLER_SETTINGS

CRAWLER_SETTINGS.headers = {
    'User-Agent': 'my-crawler/1.0 (contact: you@example.com)'
}
```

### Engine Configuration

```python
from wxpath import WXPathEngine, query
from wxpath.http.client import Crawler

crawler = Crawler(
    concurrency=8,
    per_host=2,
    timeout=10,
    respect_robots=True,
    headers={'User-Agent': 'my-app/0.1.0'}
)

engine = WXPathEngine(crawler=crawler)

items = query(
    "url('https://quotes.toscrape.com')//a/@href",
    max_depth=1,
    engine=engine
)
```

## Next Steps

- [Language Design](guide/language-design.md) - Deep dive into expression syntax
- [Configuration](guide/configuration.md) - All configuration options
- [Hooks](guide/hooks.md) - Extending wxpath with custom hooks
- [CLI](guide/cli.md) - Command-line interface usage
