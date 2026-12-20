"""Public syntax tree, validation, planning and operator extension API."""

from copy import deepcopy
from dataclasses import dataclass

from elementpath.tdop import Parser as SyntaxParser
from lxml import etree

from wxpath.core.dom import get_absolute_links_from_elem_and_xpath
from wxpath.core.models import CrawlIntent, DataIntent, ProcessIntent
from wxpath.core.ops import WxStr, get_operator, register
from wxpath.core.ops import _handle_xpath as evaluate_xpath
from wxpath.core.parser import (
    Binary,
    Click,
    ContextItem,
    Depth,
    Pages,
    Paginate,
    Segments,
    String,
    Url,
    UrlCrawl,
    UrlLiteral,
    UrlQuery,
    Xpath,
    inline_depth,
    parse,
)
from wxpath.patches import WXPathParser

__all__ = [
    'Binary', 'Click', 'ContextItem', 'CrawlIntent', 'DataIntent', 'Depth', 'Pages',
    'Paginate', 'Plan', 'ProcessIntent', 'Segments', 'String', 'Url', 'UrlCrawl',
    'UrlLiteral', 'UrlQuery', 'WxStr', 'Xpath', 'compile', 'evaluate_xpath', 'explain',
    'get_absolute_links_from_elem_and_xpath', 'parse', 'register',
]


@dataclass(frozen=True)
class Plan:
    """Validated traversal steps. Use compile() to build a reusable plan."""

    _tree: Segments | Binary
    steps: tuple[tuple[str, str], ...]
    requires_browser: bool
    inline_depth: int | None

    @property
    def segments(self) -> Segments | Binary:
        """Return a separate syntax tree for each execution."""
        return deepcopy(self._tree)

    def depth(self, max_depth: int) -> int:
        """Resolve an inline depth before the caller's default."""
        value = self.inline_depth if self.inline_depth is not None else max_depth
        if type(value) is not int or value < 0:
            raise ValueError("max_depth must be a nonnegative integer")
        return value


def _syntax(expression: str) -> None:
    # The normal XPath parser also evaluates static expressions. A plan must
    # never evaluate user functions or load resources during inspection.
    SyntaxParser.parse(WXPathParser(), expression)


def compile(expression: str | Segments | Binary | Plan) -> Plan:
    """Check operators and syntax without opening a browser or fetching documents."""
    if isinstance(expression, Plan):
        return expression
    tree = parse(expression) if isinstance(expression, str) else deepcopy(expression)
    steps: list[tuple[str, str]] = []
    browser = False
    segments = tree
    if isinstance(tree, Binary):
        get_operator(tree)
        _syntax(tree.left.value)
        steps.append(('INPUT', tree.left.value))
        segments = tree.right
    if not isinstance(segments, list) or not segments:
        raise ValueError("A crawl requires a seed such as url('https://example.org/')")
    if not isinstance(tree, Binary) and type(segments[0]) in (Xpath, UrlQuery):
        raise ValueError("A crawl requires a seed URL before an XPath selection")

    for index, node in enumerate(segments):
        if isinstance(node, Paginate):
            if not index or not isinstance(segments[index - 1], Url):
                raise ValueError("wx:paginate must directly follow url()")
            if isinstance(segments[index - 1], UrlCrawl):
                raise ValueError("Pagination cannot be combined with recursive traversal")
            get_operator(node)
            extract, click, *pages = node.args
            _syntax(extract.value)
            try:
                etree.XPath(click.value)
            except etree.XPathSyntaxError as exc:
                raise ValueError(f"Invalid click XPath: {exc}") from exc
            count = pages[0].value if pages else 100
            if type(count) is not int or count < 1:
                raise ValueError("pages must be a positive integer")
            steps.extend([
                ('EXTRACT', extract.value), ('CLICK', click.value), ('PAGES', str(count))
            ])
            browser = True
            continue
        get_operator(node)
        if isinstance(node, Url):
            for arg in node.args:
                if isinstance(arg, String):
                    steps.append(('SEED', arg.value))
                elif isinstance(arg, Xpath):
                    _syntax(arg.value)
                    label = 'RECURSE' if isinstance(node, UrlCrawl) else 'FOLLOW'
                    steps.append((label, arg.value))
        elif type(node) is Xpath:
            _syntax(node.value)
            steps.append(('EXTRACT', node.value))
        else:
            steps.append(('OPERATOR', getattr(node, 'func', type(node).__name__)))

    plan = Plan(tree, tuple(steps), browser, inline_depth(tree))
    plan.depth(1)
    return plan


def explain(expression: str | Segments | Binary | Plan, *, max_depth: int = 1) -> str:
    """Describe the default execution plan without running the query."""
    plan = compile(expression)
    backend = 'Playwright' if plan.requires_browser else 'HTTP'
    lines = [f'{label:<10}{value}' for label, value in plan.steps]
    lines.extend([f'DEPTH     {plan.depth(max_depth)}', f'BACKEND   {backend}'])
    return '\n'.join(lines)
