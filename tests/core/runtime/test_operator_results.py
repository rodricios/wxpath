import pytest

import wxpath
from tests.utils import MockCrawler
from wxpath.core.exceptions import XPathTypeError
from wxpath.core.runtime import engine

ROOT = "https://example.test/books/"
SEED = f"url('{ROOT}')"
PAGES = {
    ROOT: (
        '<h1>Books</h1><a href="one">One</a><a href="one">Again</a>'
        '<a href="">Empty</a><a href="https://example.test/two">Two</a>'
    ),
    ROOT + "one": "<title>One</title><title>Extra</title><h1>One</h1>",
    "https://example.test/two": "<title>Two</title><h1>Two</h1>",
}
TITLES = SEED + "//url(//a/@href)/map{'title': normalize-space(//title)}"


def test_xpath_error_leaves_room_for_the_next_page(monkeypatch):
    runner = wxpath.WXPathEngine(
        crawler=MockCrawler(pages=PAGES), yield_errors=True,
        limits=wxpath.CrawlLimits(max_results=1),
    )

    async def extract(row):
        return row("title")

    monkeypatch.setattr(runner, "post_extract_hooks", extract)
    error, title = wxpath.query(TITLES, engine=runner)
    assert error["__type__"] == "error"
    assert error["reason"] == "xpath_evaluation_error"
    assert error["url"] == ROOT + "one"
    assert "normalize-space" in error["exception"]
    assert title == "Two"
    assert runner.stats.errors == runner.stats.results == 1
    assert runner.stats.stop_reason == "max_results"


def test_xpath_errors_still_raise_by_default():
    runner = wxpath.WXPathEngine(crawler=MockCrawler(pages=PAGES))
    with pytest.raises(XPathTypeError):
        wxpath.query(TITLES, engine=runner)


def test_operator_fails_before_returning_an_iterator(monkeypatch):
    def fail(*args):
        raise ValueError("operator failed")

    monkeypatch.setattr(engine, "get_operator", lambda segment: fail)
    runner = wxpath.WXPathEngine(crawler=MockCrawler(pages={}), yield_errors=True)
    error, = wxpath.query(SEED, engine=runner)
    assert error["reason"] == "iterator_error"
    assert error["exception"] == "operator failed"
    assert runner.stats.errors == 1
    assert runner.stats.requests == runner.stats.results == 0


@pytest.mark.parametrize(("path", "expected"), [
    ("//url(distinct-values(//a/@href))", ["One", "Two"]),
    ("/distinct-values(//a/@href)/url(.)", ["One", "Two"]),
    ("//url(data((//a/@href)[1]))", ["One"]),
    ("//url(string((//a/@href)[1]))", ["One"]),
    ("//url(xs:anyURI('one'))", ["One"]),
])
def test_link_values_resolve_against_the_source_page(path, expected):
    runner = wxpath.WXPathEngine(crawler=MockCrawler(pages=PAGES))
    assert wxpath.query(SEED + path + "//h1/text()", engine=runner) == expected
    assert runner.stats.requests == 1 + len(expected)


def test_follow_accepts_distinct_attribute_values():
    runner = wxpath.WXPathEngine(crawler=MockCrawler(pages=PAGES))
    expr = f"url('{ROOT}', follow=distinct-values(//a/@href), depth=1)//h1/text()"
    assert wxpath.query(expr, engine=runner) == ["Books", "One", "Two"]
    assert runner.stats.requests == 3


def test_numbers_are_not_crawled_as_links():
    runner = wxpath.WXPathEngine(crawler=MockCrawler(pages=PAGES), yield_errors=True)
    error, = wxpath.query(SEED + "//url((42, 13))", engine=runner)
    assert error["reason"] == "iterator_error"
    assert error["url"] == ROOT
    assert runner.stats.requests == runner.stats.errors == 1
    assert runner.stats.results == 0
