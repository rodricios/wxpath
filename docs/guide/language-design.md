# Language Design

> **Warning:** pre-1.0.0 - APIs and contracts may change.

wxpath extends XPath with URL-fetching operators, enabling declarative web traversal expressed directly in path syntax.

## Core Operators

### `url(literal)`

Fetches content from a literal URL string:

```python
"url('https://example.com')"
```

Returns an `lxml.html.HtmlElement` representing the parsed HTML document.

### `url(xpath)`

Fetches content from URLs extracted by an XPath expression:

```python
"url('https://example.com')//url(//a/@href)"
```

The inner XPath (`//a/@href`) can return one URL or a sequence. For example,
to follow each distinct link in a list of books, use
`//url(distinct-values(//a/@href))`. Attribute values work directly, even
when XPath returns `xs:untypedAtomic` or `xs:anyURI`. Relative links resolve
against the page that contains them. The same rules apply to `follow=`.

### `///url(xpath)` - Deep Crawl (starting from descendants)

Indicates recursive<sup>*</sup> crawling. The engine follows links extracted by the XPath expression up to `max_depth`:

<sup>*</sup> The term "recursive" is used informally in this document, however, I do not mean DFS-style recursion. `wxpath` uses a FIFO queue, and we expand that queue by visiting the URLs present in the _current document_.

```python
"""
url('https://example.com')
  ///url(//a/@href)
    //title/text()
"""
```

###  `url('...', follow=...)` - Deep Crawl (starting from root)

The `follow` parameter allows you to specify a follow path for recursive crawling at the root node. While this may seem redundant and duplicated behavior found with the `///url` syntax, it is not. The `follow` parameter allows you to initiate, yes, a recursive crawl, however it also allows you to begin extracting data from the root node. This is useful in cases where you want to paginate through search pages.

```python
path_expr = """
url('https://quotes.toscrape.com/tag/humor/', follow=//li[@class='next']/a/@href)
  //div[@class='quote']
    /map{
      'author': (./span/small/text())[1],
      'text': (./span[@class='text']/text())[1]
      }
"""
```

###  `url('...', follow=..., depth=...)` - Deep Crawl (starting from root) with depth limit

The `depth` parameter allows you to specify the maximum depth of the crawl. This is useful when you want to limit the depth of the crawl to a specific number of levels.

## Expression Structure

A wxpath expression is a sequence of **segments**:

```
url(start) [///url(follow)] [extraction]
```

Where:
- `url(start)` - Initial URL(s) to fetch
- `///url(follow)` - Optional recursive crawl pattern
- `extraction` - XPath to extract data from fetched pages

### Segment Types

| Segment | Description |
|---------|-------------|
| `url('...')` | Fetch from literal URL |
| `/url(xpath)` | Fetch from XPath-extracted URLs |
| `//url(xpath)` | One-hop link following |
| `///url(xpath)` | Recursive deep crawl |
| `//wx:paginate(...)` | Extract across pages advanced by browser clicks |
| XPath | Standard XPath 3.1 expression |

## XPath 3.1 Features

wxpath uses `elementpath` for XPath 3.1 support, enabling:

### Maps

```python
"/map{ 'key1': //xpath1, 'key2': //xpath2 }"
```

### Arrays

```python
"/array{ //item1, //item2 }"
```

### Built-in Functions

Standard XPath 3.1 functions plus wxpath-specific:

| Function | Description |
|----------|-------------|
| `base-uri(.)` | Current document URL |
| `wx:current-url()` | Current document URL |
| `wx:backlink(.)` | URL that linked to current page |
| `wx:depth(.)` | Current crawl depth |
| `wx:fetch-time()` | Fetch time |
| `wx:elapsed()` | Fetch time |
| `wx:status-code()` | Current HTTP status code |
| `wx:elem()` | Current HTML element (Warning: memory will explode with deep crawls) |
| `wx:internal-links()` | Internal links |
| `wx:external-links()` | External links |
| `wx:main-article-text()` | Main article text (reimplimentation of [eatiht](https://github.com/rodricios/eatiht)) |

### Future Potential Functions

| Function | Description |
|----------|-------------|
| `post(...)` | HTTP POST |
| `wx:limit()` | Cap results at expression level |
| `wx:clean-text()` | Normalizes whitespace and newlines |
| `wx:status-text()` | Current HTTP status text |
| `wx:delay()` | Sleep for the specified number of seconds |
| `wx:headers()` | HTTP headers |


## Examples

### Extract Links with Context

```python
"""
url('https://example.com')
  //a/map{
    'text': string(.),
    'href': @href,
    'source': string(base-uri(.))
  }
"""
```

### Filtered Deep Crawl

```python
"""
url('https://en.wikipedia.org/wiki/Main_Page')
  ///url(
    //a/@href[
      starts-with(., '/wiki/')
      and not(contains(., ':'))
    ]
  )
  /map{
    'title': //h1/span/text() ! normalize-space(.),
    'url': string(base-uri(.))
  }
"""
```

### Pagination Pattern

```python
"""
url('https://example.com/page/1')
  ///url(//a[@class='next']/@href)
    //div[@class='item']/text()
"""
```

### Browser click pagination

Documentation generated by LLM - requires human review

Use `//wx:paginate(extract, click=next, pages=limit)` immediately after a
`url(...)` segment when the next page requires a browser click. The first page
counts toward `pages`. Without `pages`, the cap is 100 pages. Crawling stops
when the control is absent, disabled, or a click leaves the page unchanged.
The crawler streams extraction results from each page in order.
With the default robots policy, it checks the seed site's `/robots.txt` using
the site's scheme and port. It also checks each directly requested main-frame
navigation before fetching a clicked document. This policy does not filter
subresources or redirect chains. A new main document supplies its own HTTP status
and headers. Same-page JavaScript updates keep the current document's metadata.
If a click navigates to an HTTP error page, pagination stops and keeps earlier
rows. With `yield_errors=True`, the engine reports the failing page's URL and
status as a `bad_status` error under the default response policy.

```python
from wxpath.core.runtime.engine import WXPathEngine
from wxpath.http.client.crawler import PlaywrightCrawler

expression = """
url('https://example.com/results')
  //wx:paginate(
    //li[@class='result']/text(),
    click=//button[@aria-label='Next'],
    pages=10
  )
"""

crawler = PlaywrightCrawler(concurrency=1, per_host=1)
engine = WXPathEngine(crawler=crawler)
# Inside an async function:
# async for item in engine.run(expression, max_depth=0):
#     print(item)
```

Install the optional browser dependencies with `pip install "wxpath[playwright]"`
and install Chromium with `python -m playwright install chromium`. Click
pagination bypasses the single-URL response cache because successive pages
may share a URL. Use `follow=` or `///url(...)` for link-based pagination.

The Chromium tests in `tests/http/client/test_playwright_pagination.py` cover
allowed and blocked seeds, same-page updates, and failed navigation.

END: Documentation generated by LLM - requires human review

## Execution Model

1. **Parse** - Expression is parsed into an AST of segments
2. **Seed** - Initial `url('...')` creates the first crawl tasks
3. **BFS-ish Traversal** - Tasks are processed breadth-first with deduplication
4. **Extraction** - XPath segments extract data from fetched documents
5. **Streaming** - Results are yielded as soon as available

The engine handles:
- URL deduplication (best-effort, per-crawl)
- Concurrent fetching with configurable limits
- robots.txt compliance
- Adaptive throttling
- Retry policies

By default, an XPath evaluation error stops the run. With
`yield_errors=True`, the engine yields an error row and continues with
other pages. For example, `normalize-space(//title)` fails when two titles
match. Check the row's `url`, `reason` and `exception` to see what happened.
The failure counts once in `engine.stats.errors` and leaves the full
`max_results` budget available for data.

## Best Practices

1. **Use XPath predicates** to filter links early and avoid traversal explosion
2. **Set appropriate `max_depth`** to bound crawl scope
3. **Add `User-Agent` headers** for polite crawling
4. **Use caching** for development and resumable crawls
