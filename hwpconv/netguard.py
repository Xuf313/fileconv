import ipaddress
import os
import socket
import urllib.parse
import urllib.request

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
MAX_REDIRECTS = 5


class BlockedAddress(Exception):
    pass


def hosted():
    return bool(os.environ.get("HWPCONV_HOSTED") or os.environ.get("VERCEL"))


def check_public(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BlockedAddress(url)
    if not hosted():
        return
    if parsed.port not in (None, 80, 443):
        raise BlockedAddress(url)
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parsed.hostname, parsed.port or 443)}
    except socket.gaierror:
        raise BlockedAddress(url)
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise BlockedAddress(url)


class CheckedRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def redirect_request(self, request, response, code, message, headers, new_url):
        check_public(new_url)
        return super().redirect_request(request, response, code, message, headers, new_url)


def open_url(url, timeout, accept="*/*"):
    check_public(url)
    opener = urllib.request.build_opener(CheckedRedirects)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    return opener.open(request, timeout=timeout)
