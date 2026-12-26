"""HTTP transport for the local model runtime; never route project data remotely.

A numeric loopback is selected before transport. No ambient proxy, netrc
credential or CA bundle can silently replace the application's local contract.
"""
from urllib.parse import urlsplit,urlunsplit
from urllib import request
import requests

def is_local_http(url):
    try:
        raw=str(url)
        if any(ord(c)<32 or ord(c)==127 for c in raw):return False
        p=urlsplit(raw)
        return (p.scheme in ("http","https") and p.hostname in ("127.0.0.1","localhost","::1")
                and p.username is None and p.password is None and p.port is not None and 1<=p.port<=65535 and not p.fragment)
    except (ValueError, TypeError):
        return False

def require_local_http(url):
    if not is_local_http(url):
        raise ValueError("Non-local model endpoint blocked by local-only policy")

def _pinned_url(url):
    require_local_http(url)
    p=urlsplit(str(url))
    # Do not trust DNS/hosts resolution for the conventional localhost alias.
    # IPv6-only service users may specify the explicit [::1]:port address.
    host="127.0.0.1" if p.hostname=="localhost" else "[::1]" if p.hostname=="::1" else p.hostname
    return urlunsplit((p.scheme,f"{host}:{p.port}",p.path,p.query,""))

def _checked(response):
    if 300 <= int(response.status_code) < 400:
        response.close()
        raise requests.exceptions.RequestException("Local runtime redirect blocked")
    return response

def local_get(url, **kwargs):
    return local_request("GET",url,**kwargs)

def local_request(method, url, **kwargs):
    pinned=_pinned_url(url)
    if any(x in kwargs for x in ("proxies","allow_redirects","auth")):
        raise ValueError("Local runtime transport does not allow proxy, redirect or ambient authentication overrides")
    # Same response lifecycle as requests.api.request; caller retains the
    # response (including streaming) and owns its closure. Session trust_env
    # must be false: explicit proxies alone do not disable netrc credentials,
    # which requests can otherwise apply even over our Bearer header.
    with requests.Session() as session:
        session.trust_env=False
        return _checked(session.request(method=method,url=pinned,**kwargs,allow_redirects=False,proxies={}))

class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def open_local_probe(req, *, timeout):
    pinned=_pinned_url(req.full_url)
    local=request.Request(pinned,data=req.data,headers=dict(req.header_items()),method=req.get_method(),unverifiable=req.unverifiable)
    return request.build_opener(request.ProxyHandler({}), _NoRedirect()).open(local, timeout=timeout)
