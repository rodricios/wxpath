"""Public execution and offline compiler contracts."""

import sys
from contextlib import closing

import pytest

import wxpath
from tests.utils import MockCrawler
from wxpath import cli, compiler

ROOT = 'https://example.test/'
SEED = f"url('{ROOT}')"
EXPR = SEED + '//li/text()'
PAGES = SEED + '//wx:paginate(//li/text(),click=//a,pages=2)'


def engine(**options):
    crawler = MockCrawler(pages={ROOT: '<li>one</li><li>two</li>'})
    return wxpath.WXPathEngine(crawler=crawler, **options)


def test_reusable_plan_isolates_execution_from_mutations():
    tree = compiler.Segments([
        compiler.UrlLiteral('url', [compiler.String(ROOT)]), compiler.Xpath('//li/text()')
    ])
    plan = wxpath.compile(tree)
    tree.clear()
    plan.segments.clear()
    assert wxpath.compile(plan) is plan
    assert plan.steps == (('SEED', ROOT), ('EXTRACT', '//li/text()'))
    runner = engine()
    assert wxpath.query(plan, engine=runner) == ['one', 'two']
    assert list(wxpath.stream(plan, engine=runner)) == ['one', 'two']
    assert wxpath.query(EXPR, engine=runner) == ['one', 'two']


def test_early_close_allows_reuse():
    runner = engine()
    with closing(wxpath.stream(EXPR, engine=runner)) as rows:
        assert next(rows) == 'one'
    assert wxpath.query(EXPR, engine=runner) == ['one', 'two']


@pytest.mark.asyncio
async def test_async_api_honors_config_and_detects_nested_loops():
    runner = engine(limits=wxpath.CrawlLimits(max_results=1))
    assert [row async for row in wxpath.astream(EXPR, engine=runner)] == ['one']
    assert runner.stats.stop_reason == 'max_results'
    with pytest.raises(RuntimeError, match='astream'):
        wxpath.query(EXPR)


def test_default_engine_applies_options_without_fetching():
    limits = wxpath.CrawlLimits(allowed_domains={'other.test'})
    assert wxpath.query(EXPR, limits=limits, yield_errors=True) == []


def test_ambiguous_engine_settings_fail_early():
    with pytest.raises(ValueError, match='limits'):
        wxpath.stream(EXPR, engine=engine(), limits=wxpath.CrawlLimits())
    with pytest.raises(ValueError, match='yield_errors'):
        wxpath.astream(EXPR, engine=engine(), yield_errors=True)
    with pytest.raises(ValueError, match='Playwright'):
        wxpath.astream(PAGES, engine=engine())


def test_planning_recursion_and_multiple_seeds():
    plan = wxpath.compile(SEED + '///url(//a/@href)//h1')
    assert ('RECURSE', '//a/@href') in plan.steps
    assert wxpath.explain(plan, max_depth=2).endswith('DEPTH     2\nBACKEND   HTTP')
    multi = wxpath.compile(f"('{ROOT}', '{ROOT}two') ! url(.)//h1")
    assert multi.steps[0][0] == 'INPUT'
    assert ('FOLLOW', '.') in multi.steps


@pytest.mark.parametrize('depth', [0, 3])
def test_inline_depth_wins(depth):
    plan = wxpath.compile(f"url('{ROOT}',follow=//a/@href,depth={depth})//title/text()")
    assert plan.depth(1) == depth


def test_operator_extension():
    class Constant:
        pass

    @compiler.register(Constant)
    def constant(elem, segments, depth):
        yield compiler.DataIntent(value=42)

    plan = wxpath.compile(compiler.Segments([Constant()]))
    assert plan.steps == (('OPERATOR', 'Constant'),)
    assert wxpath.query(plan, engine=engine()) == [42]


def test_reject_unregistered_operator_and_invalid_depth():
    with pytest.raises(ValueError, match='Unknown operation'):
        wxpath.compile(compiler.Segments([object()]))
    with pytest.raises(ValueError, match='max_depth'):
        wxpath.explain(EXPR, max_depth=-1)


def test_explain_does_not_create_browser_or_engine(monkeypatch, capsys):
    def fail(**kwargs):
        pytest.fail('Execution during offline planning')

    monkeypatch.setattr(cli, 'PlaywrightCrawler', fail)
    monkeypatch.setattr(cli, 'WXPathEngine', fail)
    monkeypatch.setattr(sys, 'argv', ['wxpath', '--explain', PAGES])
    cli.main()
    output = capsys.readouterr().out
    assert output.strip() == wxpath.explain(PAGES)
    assert 'CLICK     //a\nPAGES     2' in output
    assert output.endswith('BACKEND   Playwright\n')


@pytest.mark.parametrize('expr', ['//li', SEED + '//li[', PAGES.replace('//a,', '///,')])
def test_invalid_expression_is_a_usage_error(expr, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', ['wxpath', '--explain', expr])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    assert 'error:' in capsys.readouterr().err
