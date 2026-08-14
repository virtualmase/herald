from herald.validator.news import fetch as fetchmod
from herald.validator.news.fetch import fetch, is_safe_fetch_url


def test_blocks_non_http_schemes():
    assert is_safe_fetch_url("file:///etc/passwd") is False
    assert is_safe_fetch_url("ftp://example.com/x") is False
    assert is_safe_fetch_url("gopher://example.com") is False


def test_blocks_literal_private_and_metadata_ips():
    assert is_safe_fetch_url("http://169.254.169.254/latest/meta-data") is False  # link-local
    assert is_safe_fetch_url("http://127.0.0.1/") is False
    assert is_safe_fetch_url("http://10.0.0.1/") is False
    assert is_safe_fetch_url("http://192.168.1.1/") is False
    assert is_safe_fetch_url("http://100.64.0.1/") is False  # carrier-grade NAT shared space
    assert is_safe_fetch_url("http://192.0.2.1/") is False   # documentation-only TEST-NET
    assert is_safe_fetch_url("http://198.18.0.1/") is False  # benchmark range


def test_blocks_decimal_hex_octal_ip_encodings(monkeypatch):
    # the OS resolver maps all of these to 127.0.0.1 — must be blocked
    monkeypatch.setattr(fetchmod, "_resolve_ips", lambda host: ["127.0.0.1"])
    assert is_safe_fetch_url("http://2130706433/") is False
    assert is_safe_fetch_url("http://0x7f000001/") is False
    assert is_safe_fetch_url("http://0177.0.0.1/") is False


def test_blocks_hostname_resolving_to_private(monkeypatch):
    monkeypatch.setattr(fetchmod, "_resolve_ips", lambda host: ["10.1.2.3"])
    assert is_safe_fetch_url("http://internal.evil.test/") is False


def test_allows_public(monkeypatch):
    monkeypatch.setattr(fetchmod, "_resolve_ips", lambda host: ["93.184.216.34"])
    assert is_safe_fetch_url("https://www.example.com/a") is True
    assert is_safe_fetch_url("http://8.8.8.8/") is True  # literal public, no resolve


def test_unresolvable_host_blocked(monkeypatch):
    def boom(host):
        raise OSError("nxdomain")
    monkeypatch.setattr(fetchmod, "_resolve_ips", boom)
    assert is_safe_fetch_url("http://nope.invalid/") is False


def test_fetch_refuses_unsafe_url_without_calling_provider(monkeypatch):
    called = []
    monkeypatch.setattr(fetchmod, "_http_get", lambda u: called.append(u) or (200, u, b"x" * 1000))
    r = fetch("http://169.254.169.254/latest/meta-data")
    assert r.ok is False and called == []


def test_direct_fetch_pins_approved_ip_and_preserves_host_and_sni(monkeypatch):
    seen = {}

    class Response:
        is_redirect = False
        status_code = 200
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_bytes(self):
            yield b"article body"

    class Client:
        def __init__(self, **kwargs):
            seen["client"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, **kwargs):
            seen.update(method=method, url=url, kwargs=kwargs)
            return Response()

    monkeypatch.setattr(fetchmod, "_resolve_ips", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(fetchmod.httpx, "Client", Client)

    status, final_url, body = fetchmod._http_get("https://example.com/story")

    assert (status, final_url, body) == (200, "https://example.com/story", b"article body")
    assert seen["url"] == "https://93.184.216.34/story"
    assert seen["kwargs"]["headers"]["Host"] == "example.com"
    assert seen["kwargs"]["extensions"]["sni_hostname"] == "example.com"
    assert seen["client"]["trust_env"] is False


def test_redirect_to_private_address_is_blocked_before_second_connect(monkeypatch):
    calls = []

    class Response:
        is_redirect = True
        status_code = 302
        headers = {"location": "http://169.254.169.254/latest/meta-data"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, **kwargs):
            calls.append(url)
            return Response()

    monkeypatch.setattr(fetchmod, "_resolve_ips", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(fetchmod.httpx, "Client", Client)

    try:
        fetchmod._http_get("https://example.com/redirect")
        assert False, "private redirect should raise"
    except ValueError as exc:
        assert "unsafe fetch host" in str(exc)
    assert calls == ["https://93.184.216.34/redirect"]
