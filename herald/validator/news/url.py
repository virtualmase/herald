"""Canonical URL normalization. Identical across validators so attribution is deterministic."""

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

_PCT = re.compile(r'%[0-9a-fA-F]{2}')

_TRACKING_EXACT = {
    "fbclid", "gclid", "gbraid", "wbraid", "msclkid",
    "mc_cid", "mc_eid", "igshid", "ref", "ref_src",
}


def _keep_param(key: str) -> bool:
    k = key.lower()
    return not k.startswith("utm_") and k not in _TRACKING_EXACT


def _canon_host(host: str) -> str:
    host = (host or "").rstrip(".")  # drop fully-qualified trailing dot
    try:
        return host.encode("idna").decode("ascii")  # stable across Unicode/punycode forms
    except Exception:
        return host  # IPv6 / overlong labels: leave as-is, identically on every validator


def canonicalize(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        port = parts.port  # validates non-numeric and out-of-range ports
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("malformed article URL") from exc
    scheme = parts.scheme.lower()
    host = _canon_host(parts.hostname)
    if scheme not in ("http", "https") or not host:
        raise ValueError("article URL must be absolute HTTP(S)")
    if parts.username is not None or parts.password is not None:
        raise ValueError("article URL must not contain user information")
    bracket = f"[{host}]" if ":" in host else host  # preserve IPv6 brackets

    netloc = bracket
    if port and not (
        (scheme == "http" and port == 80)
        or (scheme == "https" and port == 443)
    ):
        netloc = f"{bracket}:{port}"

    query_pairs = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if _keep_param(k)
    )
    query = urlencode(query_pairs)

    path = _PCT.sub(lambda m: m.group(0).upper(), parts.path)  # normalize %xx case
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    if path == "/":
        path = ""

    return urlunsplit((scheme, netloc, path, query, ""))


def article_id(url: str) -> str:
    return hashlib.sha256(canonicalize(url).encode("utf-8")).hexdigest()


def host_of(url: str) -> str:
    # Canonicalization performs the shared syntax, scheme, credential and port checks.
    return _canon_host(urlsplit(canonicalize(url)).hostname)
