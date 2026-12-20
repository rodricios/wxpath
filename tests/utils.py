import asyncio

from wxpath.http.client.response import Response


class MockCrawler:
    """Feed the engine predefined HTML bodies without making network requests."""

    def __init__(self, *args, pages=None, **kwargs):
        self.pages = pages
        self._queue = asyncio.Queue()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    def submit(self, request):
        body = self.pages.get(request.url)
        resp = Response(
            request=request,
            status=200,
            body=body,
            headers={}
        )
        self._queue.put_nowait(resp)

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self._queue.get()
    

class MockCrawlerWithErrors(MockCrawler):
    """Mock crawler that can simulate various error scenarios."""
    def __init__(self, responses_by_url, error_responses=None, unexpected_responses=None):
        """
        Args:
            responses_by_url: Dict mapping URL to Response object (normal responses)
            error_responses: Dict mapping URL to Exception (network errors)
            unexpected_responses: List of Response objects for unexpected URLs (URLs not submitted)
        """
        super().__init__()
        self._responses_by_url = responses_by_url or {}
        self._error_responses = error_responses or {}
        for response in unexpected_responses or []:
            self._queue.put_nowait(response)

    def submit(self, request):
        if request.url in self._error_responses:
            error = self._error_responses[request.url]
            response = Response(request, 0, b"", headers={}, error=error)
        else:
            response = self._responses_by_url[request.url]
        self._queue.put_nowait(response)
