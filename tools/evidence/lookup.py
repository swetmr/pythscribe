"""The ONE recording client (spec 19-11-26 section 5.5, INV-29, INV-30): the only code path that performs an
external lookup for a producer.

    obs = lookup.observe(root, producer, path, service, canonical, port=None)

The producer passes ``(service, canonical request)``. The client resolves the lookup rule in force at HEAD
(``assurance/policies.json`` ``lookups``), computes the wire form from it, sends exactly that request to an
endpoint the rule lists (registered in ``endpoints``; only a loopback endpoint's port is run configuration)
and returns the observation ``{request, observed_at, transport, response}``: the request identity it sent,
the time, the transport outcome and the response as digests only (``body_sha256``, each registered header's
value sha256 or null) -- no third-party bytes are stored. The writer stamps the execution header and stores
the observation unchanged.

Redirects: the client never follows one; a 3xx response is the observation of the request it answers.

Replay (INV-30): asked at HEAD for a (service, endpoint, canonical request) that an envelope of the same
execution header already holds (pending or committed), the client returns that stored observation instead of
calling the service again, so a same-HEAD re-emission is byte-identical.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path

from tools.evidence import closure, core, v2


class LookupRefused(RuntimeError):
    """The client refused; no request was sent."""


def _policies(root):
    return v2.Policies(v2.load_json_bytes((Path(root) / v2.POLICIES).read_bytes()))


def request_identity(root, producer, path, service, canonical):
    """(request identity, endpoint base, classification body) from the rule in force at HEAD."""
    pol = _policies(root)
    pp = f"{producer}/{path}"
    ver = v2.in_force_version(pol.lookups, pp, service)
    if ver is None:
        raise LookupRefused(f"no lookup rule registered for {pp} {service}: a producer without one makes no lookup")
    rule = pol.lookups[pp][service][str(ver)]
    eps = rule.get("endpoints") or []
    ep = eps[0] if eps else None
    epdef = pol.get("endpoints", ep["id"], ep["version"]) if isinstance(ep, dict) else None
    if epdef is None:
        raise LookupRefused("lookup endpoint not registered")
    cls = pol.get("classifications", rule["classification"]["id"], rule["classification"]["version"])
    req = {"canonical": canonical, "endpoint": ep, "lookup": {"version": ver}, "service": service,
           "wire": v2.wire_of(rule, canonical)}
    return req, epdef["base"], cls


def _stored(root, execution, req):
    """The first stored observation (by observed_at) of ``req`` under ``execution`` (replay)."""
    d = Path(root) / closure.EXT_DIR
    if not d.is_dir():
        return None
    hits = []
    for p in sorted(d.iterdir()):
        try:
            env = core.parse_line(p.read_bytes().rstrip(b"\n"))
        except ValueError:
            continue
        if isinstance(env, dict) and env.get("execution") == execution and env.get("request") == req:
            hits.append(env)
    if not hits:
        return None
    env = min(hits, key=lambda e: e["observed_at"])
    return {k: env[k] for k in ("observed_at", "request", "response", "transport")}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The client sends exactly the one request its identity records (5.5, INV-29): a 3xx is the ANSWER to that
    request, stored as observed (status and registered headers as digests) and classified like any status; it is
    never re-issued to its ``Location`` (CPython's default ``HTTPRedirectHandler.redirect_request`` would send a
    second request, to a target no lookup rule derived and no registered endpoint names, and return that hop's
    response under the first request's identity)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener(loopback):
    """The client's one opener: no implicit redirect, and (for a loopback endpoint) no proxy."""
    handlers = [_NoRedirect()]
    if loopback:
        handlers.append(urllib.request.ProxyHandler({}))
    op = urllib.request.build_opener(*handlers)
    follow = [h for h in op.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)
              and not isinstance(h, _NoRedirect)]
    if follow:                                    # build_opener replaces the default by subclass; assert it did
        raise LookupRefused("lookup client: a redirect-following handler is installed")
    return op


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def observe(root, producer, path, service, canonical, port=None, base=None, timeout=5.0, replay=True):
    root = Path(root)
    req, reg_base, cls = request_identity(root, producer, path, service, canonical)
    if base is not None and base != reg_base:
        raise LookupRefused(f"lookup endpoint not registered: {base!r} is not the registered base of "
                            f"{req['endpoint']['id']}@{req['endpoint']['version']}")
    loopback = reg_base.startswith("http://127.0.0.1") or reg_base.startswith("http://localhost")
    if port is not None and not loopback:
        raise LookupRefused("only a loopback endpoint's port is run configuration")
    if replay:
        marker = v2.read_marker(root)
        execution = {"commit": core.git_text(root, "rev-parse", "HEAD"), "origin": v2.derive_origin(marker),
                     "path": path, "producer": producer}
        got = _stored(root, execution, req)
        if got is not None:
            return got
    url = reg_base + (f":{port}" if port is not None else "") + req["wire"]["target"]
    headers_reg = (cls or {}).get("headers", [])
    observed_at = now_utc()
    opener = _opener(loopback)
    rq = urllib.request.Request(url, method=req["wire"]["method"])
    status, hdrs, body, transport = None, None, None, "completed"
    try:
        with opener.open(rq, timeout=timeout) as resp:
            status, hdrs, body = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        status, hdrs, body = e.code, e.headers, e.read()
    except urllib.error.URLError as e:
        r = e.reason
        transport = ("dns_failure" if isinstance(r, socket.gaierror) else
                     "connect_timeout" if isinstance(r, (socket.timeout, TimeoutError)) else
                     "connection_reset" if isinstance(r, ConnectionResetError) else
                     "tls_failure" if "SSL" in type(r).__name__ else "connection_reset")
    except (socket.timeout, TimeoutError):
        transport = "read_timeout"
    except ConnectionResetError:
        transport = "connection_reset"
    response = None
    if transport == "completed":
        hd = {h: (hashlib.sha256(hdrs.get(h).encode("utf-8")).hexdigest() if hdrs.get(h) is not None else None)
              for h in headers_reg}
        response = {"body_sha256": hashlib.sha256(body or b"").hexdigest(), "headers": hd, "status": status}
    return {"observed_at": observed_at, "request": req, "response": response, "transport": transport}
