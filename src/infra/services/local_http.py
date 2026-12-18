"""HTTP access used for the local model runtime; never route project data remotely."""
from urllib.parse import urlsplit
from urllib import request
import requests

def is_local_http(url):
    try:
        p = urlsplit(str(url))
        return (p.scheme in ("http","https") and p.hostname in ("127.0.0.1","localhost","::1")
                and p.username is None and p.password is None and p.port is not None)
    except (ValueError, TypeError):
        return False

def require_local_http(url):
    if not is_local_http(url):
        raise ValueError("Non-local model endpoint blocked by local-only policy")

def _checked(response):
    if 300 <= int(response.status_code) < 400:
        response.close()
        raise requests.exceptions.RequestException("Local runtime redirect blocked")
    return response

def local_get(url, **kwargs):
    require_local_http(url)
    return _checked(requests.get(url, **kwargs, allow_redirects=False,
                  proxies={"http":"","https":"","all":""}))

def local_request(method, url, **kwargs):
    require_local_http(url)
    return _checked(requests.request(method=method, url=url, **kwargs, allow_redirects=False,
                  proxies={"http":"","https":"","all":""}))

class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def open_local_probe(req, *, timeout):
    require_local_http(req.full_url)
    return request.build_opener(request.ProxyHandler({}), _NoRedirect()).open(req, timeout=timeout)
