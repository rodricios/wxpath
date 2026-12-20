from urllib.parse import urljoin

from elementpath.datatypes import AnyURI, UntypedAtomic

Link = str | UntypedAtomic | AnyURI


def _make_links_absolute(links: Link | list[Link], base_url: str) -> list[str]:
    """
    Convert relative links to absolute links based on the base URL.

    Args:
        links: A single XPath link or a sequence of links.
        base_url (str): The base URL to resolve relative links against.

    Returns:
        List of absolute URLs.
    """
    if base_url is None:
        raise ValueError("base_url must not be None when making links absolute.")
    if not isinstance(links, list):
        links = [links]

    urls = []
    for link in links:
        if not isinstance(link, Link):
            raise TypeError(f"Expected a URL string, got {type(link).__name__}")
        href = str(link).strip()
        if href:
            urls.append(urljoin(base_url, href))
    return urls


def get_absolute_links_from_elem_and_xpath(elem, xpath):
    base_url = getattr(elem, 'base_url', None)
    return _make_links_absolute(elem.xpath3(xpath), base_url)
