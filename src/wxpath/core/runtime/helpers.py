from codecs import BOM_UTF8, BOM_UTF16_BE, BOM_UTF16_LE
from copy import deepcopy

from aiohttp.helpers import parse_mimetype
from lxml import etree, html

from wxpath import patches
from wxpath.http.client.response import Response


def _html_parser(content: bytes | str, response: Response | None) -> etree.HTMLParser:
    default = patches.html_parser_with_xpath3
    if isinstance(content, str) or response is None or not response.headers:
        return default
    if content.startswith((BOM_UTF8, BOM_UTF16_BE, BOM_UTF16_LE)):
        return default

    content_type = next(
        (value for name, value in response.headers.items() if name.lower() == 'content-type'), ''
    )
    charset = parse_mimetype(content_type).parameters.get('charset')
    if not charset:
        return default

    try:
        parser = etree.HTMLParser(encoding=charset)
    except (LookupError, ValueError):
        return default  # Let libxml2 look for an in-document declaration.
    parser.set_element_class_lookup(patches.lookup)
    return parser


def parse_html(content, base_url=None, response=None, **elem_kv_pairs) -> html.HtmlElement:
    elem = etree.HTML(content, parser=_html_parser(content, response), base_url=base_url)
    # ElementPath needs a single root. Copy it without re-encoding its text.
    if elem.getnext() is not None:
        elem = deepcopy(elem)
    if base_url:
        elem.base_url = base_url
    if response is not None:
        elem.response = response
    for k, v in elem_kv_pairs.items():
        elem.set(k, str(v))
    return elem
