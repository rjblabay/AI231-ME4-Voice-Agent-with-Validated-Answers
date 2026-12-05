"""Bounded HTTPS evidence acquisition; fetched pages never supply instructions."""
from datetime import date
from html.parser import HTMLParser
import http.client
import ipaddress
import re
import socket
import time
from urllib.parse import urlparse,urljoin
import os


class UnsafeSource(ValueError):
    pass


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.text = []
        self.published = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style', 'noscript'):
            self.skip += 1
        key = attrs.get('property', attrs.get('name', '')).lower()
        if key in ('article:published_time', 'citation_publication_date', 'datepublished', 'date'):
            found = re.search(r'\d{4}[-/]\d{2}[-/]\d{2}', attrs.get('content', ''))
            if found:
                try: self.published = date.fromisoformat(found[0].replace('/', '-')).isoformat()
                except ValueError: pass

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'noscript') and self.skip:
            self.skip -= 1

    def handle_data(self, text):
        if not self.skip and text.strip():
            self.text.append(text.strip())


def public_addresses(url):
    parsed = urlparse(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise UnsafeSource('Evidence URLs must be public HTTPS without credentials')
    addresses = sorted({r[4][0] for r in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)},
                       key=lambda address:(ipaddress.ip_address(address).version,address))
    if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise UnsafeSource('Private or reserved evidence host')
    return parsed, addresses


def fetch_source(url,redirects=0):
    parsed, addresses = public_addresses(url)
    connection = http.client.HTTPSConnection(parsed.hostname, timeout=8)
    # Pin the validated address; HTTPSConnection retains hostname-based TLS checks.
    connection._create_connection = lambda address, timeout=8, source_address=None: socket.create_connection(
        (addresses[0], 443), timeout, source_address)
    try:
        path = parsed.path or '/'
        if parsed.query: path += '?' + parsed.query
        connection.request('GET', path, headers={'User-Agent': 'ME4-research/1.0', 'Accept-Encoding': 'identity'})
        response = connection.getresponse()
        if response.status in (301,302,303,307,308) and redirects>0:
            target=response.getheader('Location')
            if not target:raise ValueError('Evidence redirect missing location')
            resolved=urljoin(url,target)
            # Every hop is separately checked and pinned by public_addresses;
            # HTTPS downgrade/private redirects remain prohibited.
            page=fetch_source(resolved,redirects=min(redirects,2)-1)
            page.setdefault('resolved_url',resolved)
            return page
        if response.status != 200:
            raise ValueError('Evidence page unavailable; redirects are not followed')
        if 'text/html' not in response.getheader('Content-Type', ''):
            raise ValueError('Evidence page is not HTML')
        chunks, size = [], 0
        deadline = time.monotonic() + 8
        while size <= 512_000:
            if time.monotonic() >= deadline: raise TimeoutError('Evidence read time limit')
            chunk = response.read1(min(8192, 512_001-size))
            if not chunk: break
            chunks.append(chunk)
            size += len(chunk)
        raw = b''.join(chunks)
        if len(raw) > 512_000: raise ValueError('Evidence page exceeds read limit')
        page = Page()
        page.feed(raw.decode('utf-8', errors='replace'))
        return {'text': ' '.join(page.text)[:80_000], 'published': page.published}
    finally:
        connection.close()


def search_sources(query):
    if not os.environ.get('OLLAMA_API_KEY'):
        from app.task_engine import TaskFailure
        raise TaskFailure('credentials')
    from app.mcp.task_tools import web_search
    return web_search(query)['results']
