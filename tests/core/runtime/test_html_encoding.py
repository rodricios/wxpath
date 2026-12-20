from unittest.mock import AsyncMock, MagicMock

import pytest

from wxpath.core.runtime.helpers import parse_html
from wxpath.http.client import Request, Response
from wxpath.http.client.crawler import FlareSolverrCrawler

URL = 'https://example.org/'


@pytest.mark.parametrize(('content_type', 'body'), [
    ('text/html; Charset="UTF-8"', b'<meta charset=windows-1252><p>\xe2\x80\x93</p>'),
    ('text/html; charset=windows-1252', b'<p>\x96</p>'),
    ('text/html; charset=windows-1252', b'\xef\xbb\xbf<p>\xe2\x80\x93</p>'),
    ('text/html; charset=windows-1252', '<p>\u2013</p>'),
    ('text/html; charset=unknown', b'<meta charset=utf-8><p>\xe2\x80\x93</p>'),
    ('text/html', b'<meta charset=windows-1252><p>\x96</p>'),
])
def test_parse_html_respects_the_input_encoding(content_type, body):
    response = Response(Request(URL), 200, body, headers={'content-type': content_type})
    root = parse_html(body, base_url=URL, response=response)
    assert root.xpath3('//p/text()') == ['\u2013']
    assert root.response.body == body


def test_trailing_comment_preserves_unicode_and_response():
    body = '<html><body><p>\u2013</p></body></html><!-- end -->'
    response = Response(Request(URL), 200, body)
    root = parse_html(body, base_url=URL, response=response)
    assert root.getnext() is None
    assert root.xpath3('//p/text()') == ['\u2013']
    assert root.xpath3('string(base-uri(.))') == URL
    assert root.response is response


@pytest.mark.asyncio
async def test_rendered_html_is_already_decoded():
    solution = {
        'headers': {'Content-Type': 'text/html; charset=windows-1252'},
        'response': '<p>\u2013</p>',
    }
    crawler = FlareSolverrCrawler()
    crawler._session = MagicMock()
    reply = crawler._session.post.return_value.__aenter__.return_value
    reply.json = AsyncMock(return_value={'status': 'ok', 'solution': solution})

    response = await crawler._fetch_one(Request(URL))
    root = parse_html(response.body, response=response)
    assert root.xpath3('//p/text()') == ['\u2013']
