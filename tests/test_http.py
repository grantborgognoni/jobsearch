"""The HTTP client, with a fake transport and fake clocks. Nothing here uses the network."""

from __future__ import annotations

import email.message
import gzip
import io
import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import format_datetime

import pytest

from jobsearch import http
from jobsearch.http import (
    DEFAULT_TTL,
    USER_AGENT,
    FetchError,
    HostSpacing,
    HttpClient,
    HttpStatusError,
    NotFound,
    TlsError,
    TlsSetupError,
    TooLarge,
    make_ssl_context,
    parse_retry_after,
)

URL = "https://boards-api.greenhouse.io/v1/boards/initech/jobs?content=true"
BODY = b'{"jobs": []}'


class FakeClock:
    """Wall and monotonic time that only move when something sleeps."""

    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now
        self.mono = 1000.0
        self.sleeps: list[float] = []
        self._lock = threading.Lock()

    def time(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.mono

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self.sleeps.append(seconds)
            self.now += seconds
            self.mono += seconds

    def advance(self, seconds: float) -> None:
        self.now += seconds
        self.mono += seconds


def headers(**values: str) -> email.message.Message:
    message = email.message.Message()
    for name, value in values.items():
        message[name.replace("_", "-")] = value
    return message


class FakeResponse:
    def __init__(self, body: bytes = BODY, status: int = 200, **header_values: str) -> None:
        self.status = status
        self.headers = headers(**header_values)
        self._stream = io.BytesIO(body)
        self.closed = False

    def read(self, amt: int = -1) -> bytes:
        return self._stream.read(amt)

    def close(self) -> None:
        self.closed = True


def http_error(status: int, **header_values: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(URL, status, "error", headers(**header_values), io.BytesIO())


class FakeTransport:
    """Replays scripted outcomes: a response, an exception, or a callable making one."""

    def __init__(self, *outcomes) -> None:
        self.outcomes = list(outcomes)
        self.requests = []
        self._lock = threading.Lock()

    def __call__(self, request, timeout):
        with self._lock:
            self.requests.append((request, timeout))
            outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if callable(outcome) and not isinstance(outcome, FakeResponse):
            outcome = outcome(request)
        if isinstance(outcome, BaseException):
            raise outcome
        if type(outcome) is FakeResponse:
            # A fresh copy each time, so a repeated outcome can be read again.
            body = outcome._stream.getvalue()
            return FakeResponse(body, outcome.status, **dict(outcome.headers.items()))
        return outcome

    @property
    def calls(self) -> int:
        return len(self.requests)


def client(tmp_path, transport, clock=None, **options) -> HttpClient:
    clock = clock or FakeClock()
    options.setdefault("min_interval", 0)
    return HttpClient(
        tmp_path / "cache",
        transport=transport,
        clock=clock.time,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        **options,
    )


# Requests -------------------------------------------------------------------------


def test_sends_an_honest_user_agent_and_asks_for_gzip(tmp_path):
    transport = FakeTransport(FakeResponse())
    response = client(tmp_path, transport, timeout=12).get(URL)
    request, timeout = transport.requests[0]
    assert request.get_header("User-agent") == USER_AGENT
    assert USER_AGENT.startswith("jobsearch/")
    assert "https://github.com/" in USER_AGENT
    assert request.get_header("Accept-encoding") == "gzip"
    assert timeout == 12
    assert response.body == BODY and not response.from_cache and not response.stale


def test_only_https_is_fetched(tmp_path):
    transport = FakeTransport(FakeResponse())
    with pytest.raises(FetchError, match="https"):
        client(tmp_path, transport).get("http://example.com/jobs")
    assert transport.calls == 0


def test_get_json_decodes_and_rejects_non_json(tmp_path):
    good = client(tmp_path, FakeTransport(FakeResponse(b'{"a": 1}')))
    assert good.get_json(URL) == {"a": 1}
    bad = client(tmp_path / "other", FakeTransport(FakeResponse(b"<html>")))
    with pytest.raises(FetchError, match="JSON"):
        bad.get_json(URL)


# Cache ----------------------------------------------------------------------------


def test_cache_hit_within_ttl(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(FakeResponse())
    http_client = client(tmp_path, transport, clock)
    http_client.get(URL)
    clock.advance(DEFAULT_TTL - 1)
    again = http_client.get(URL)
    assert transport.calls == 1
    assert again.from_cache and again.body == BODY and not again.stale


def test_cache_is_shared_through_the_folder(tmp_path):
    clock = FakeClock()
    client(tmp_path, FakeTransport(FakeResponse()), clock).get(URL)
    transport = FakeTransport(FakeResponse(b"new"))
    assert client(tmp_path, transport, clock).get(URL).body == BODY
    assert transport.calls == 0


def test_cache_expires_after_ttl(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(FakeResponse(b'{"v": 1}'), FakeResponse(b'{"v": 2}'))
    http_client = client(tmp_path, transport, clock, ttl=60)
    assert http_client.get_json(URL) == {"v": 1}
    clock.advance(61)
    assert http_client.get_json(URL) == {"v": 2}
    assert transport.calls == 2
    # The refreshed copy is what's cached now.
    clock.advance(1)
    assert http_client.get_json(URL) == {"v": 2}
    assert transport.calls == 2


def test_cache_is_keyed_by_the_whole_url(tmp_path):
    transport = FakeTransport(FakeResponse(b"1"), FakeResponse(b"2"))
    http_client = client(tmp_path, transport)
    assert http_client.get(URL).body == b"1"
    assert http_client.get(URL + "&page=2").body == b"2"


def test_corrupt_cache_entries_are_ignored(tmp_path):
    transport = FakeTransport(FakeResponse())
    http_client = client(tmp_path, transport)
    http_client.get(URL)
    for path in (tmp_path / "cache").iterdir():
        path.write_bytes(b"not a header\n")
    assert http_client.get(URL).body == BODY
    assert transport.calls == 2


def test_no_cache_folder_means_no_cache(tmp_path):
    transport = FakeTransport(FakeResponse())
    clock = FakeClock()
    http_client = HttpClient(
        None, transport=transport, clock=clock.time, monotonic=clock.monotonic, sleep=clock.sleep
    )
    http_client.get(URL)
    http_client.get(URL)
    assert transport.calls == 2


# POST -----------------------------------------------------------------------------

POST_URL = "https://initech.wd5.myworkdayjobs.com/wday/cxs/initech/External/jobs"


def test_post_json_sends_a_json_body(tmp_path):
    transport = FakeTransport(FakeResponse(b'{"total": 1}'))
    result = client(tmp_path, transport).post_json(POST_URL, {"offset": 0, "limit": 20})
    request, _ = transport.requests[0]
    assert result == {"total": 1}
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("User-agent") == USER_AGENT
    assert json.loads(request.data) == {"offset": 0, "limit": 20}


def test_get_stays_a_get_without_a_body(tmp_path):
    transport = FakeTransport(FakeResponse())
    client(tmp_path, transport).get(URL)
    request, _ = transport.requests[0]
    assert request.get_method() == "GET" and request.data is None
    assert request.get_header("Content-type") is None


def test_post_cache_is_keyed_by_url_and_body(tmp_path):
    transport = FakeTransport(FakeResponse(b"1"), FakeResponse(b"2"), FakeResponse(b"3"))
    http_client = client(tmp_path, transport)
    assert http_client.post(POST_URL, {"offset": 0, "limit": 20}).body == b"1"
    assert http_client.post(POST_URL, {"offset": 20, "limit": 20}).body == b"2"
    # Key order doesn't make a new entry.
    again = http_client.post(POST_URL, {"limit": 20, "offset": 0})
    assert again.body == b"1" and again.from_cache and again.url == POST_URL
    # A GET of the same URL is a different request.
    assert http_client.get(POST_URL).body == b"3"
    assert transport.calls == 3


def test_post_retries_and_serves_stale_like_get(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(http_error(503), FakeResponse(b'{"v": 1}'), http_error(503))
    http_client = client(tmp_path, transport, clock, ttl=60, retries=1)
    assert http_client.post_json(POST_URL, {"offset": 0}) == {"v": 1}
    assert transport.calls == 2 and clock.sleeps
    clock.advance(120)
    response = http_client.post(POST_URL, {"offset": 0})
    assert response.stale and response.body == b'{"v": 1}' and response.url == POST_URL


def test_post_404_raises_not_found(tmp_path):
    transport = FakeTransport(http_error(404))
    with pytest.raises(NotFound):
        client(tmp_path, transport).post_json(POST_URL, {"offset": 0})
    assert transport.calls == 1


def test_stale_copy_is_served_when_a_refresh_fails(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(FakeResponse(), http_error(503))
    http_client = client(tmp_path, transport, clock, ttl=60, retries=1)
    http_client.get(URL)
    clock.advance(120)
    response = http_client.get(URL)
    assert response.stale and response.from_cache and response.body == BODY
    assert isinstance(response.error, HttpStatusError) and response.error.status == 503
    assert transport.calls == 3  # one fetch, then a failed refresh and its retry


def test_stale_copy_is_also_served_on_network_errors(tmp_path):
    clock = FakeClock()
    offline = urllib.error.URLError(OSError("nodename nor servname provided"))
    transport = FakeTransport(FakeResponse(), offline)
    http_client = client(tmp_path, transport, clock, ttl=60)
    http_client.get(URL)
    clock.advance(120)
    response = http_client.get(URL)
    assert response.stale and "nodename" in str(response.error)


def test_too_old_copies_are_not_served(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(FakeResponse(), http_error(503))
    http_client = client(tmp_path, transport, clock, ttl=60, max_stale=3600, retries=0)
    http_client.get(URL)
    clock.advance(3601)
    with pytest.raises(HttpStatusError):
        http_client.get(URL)


def test_a_failed_refresh_without_a_cached_copy_raises(tmp_path):
    with pytest.raises(HttpStatusError):
        client(tmp_path, FakeTransport(http_error(502)), retries=0).get(URL)


# Errors and retries ---------------------------------------------------------------


def test_404_raises_not_found_without_retrying(tmp_path):
    transport = FakeTransport(http_error(404))
    with pytest.raises(NotFound, match="board token"):
        client(tmp_path, transport).get(URL)
    assert transport.calls == 1


def test_404_is_not_hidden_by_a_stale_copy(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(FakeResponse(), http_error(404))
    http_client = client(tmp_path, transport, clock, ttl=60)
    http_client.get(URL)
    clock.advance(120)
    with pytest.raises(NotFound):
        http_client.get(URL)


def test_404_returned_as_a_response_is_also_not_found(tmp_path):
    with pytest.raises(NotFound):
        client(tmp_path, FakeTransport(FakeResponse(b"", status=404))).get(URL)


def test_other_client_errors_are_not_retried(tmp_path):
    transport = FakeTransport(http_error(403))
    with pytest.raises(HttpStatusError) as caught:
        client(tmp_path, transport).get(URL)
    assert caught.value.status == 403 and transport.calls == 1


def test_5xx_retries_with_exponential_backoff(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(http_error(503), http_error(500), http_error(502), FakeResponse())
    response = client(tmp_path, transport, clock, backoff=1.0).get(URL)
    assert response.body == BODY
    assert transport.calls == 4
    assert clock.sleeps == [1.0, 2.0, 4.0]


def test_retries_give_up_with_the_last_error(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(http_error(503))
    with pytest.raises(HttpStatusError) as caught:
        client(tmp_path, transport, clock, retries=2, backoff=0.5).get(URL)
    assert caught.value.status == 503
    assert transport.calls == 3
    assert clock.sleeps == [0.5, 1.0]


def test_backoff_is_capped(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(http_error(500), http_error(500), FakeResponse())
    client(tmp_path, transport, clock, backoff=20.0).get(URL)
    assert clock.sleeps == [20.0, http.MAX_BACKOFF]


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("timed out"),
        urllib.error.URLError(TimeoutError("timed out")),
        ConnectionResetError("reset"),
        urllib.error.URLError(ConnectionRefusedError("refused")),
    ],
)
def test_timeouts_and_dropped_connections_are_retried(tmp_path, failure):
    clock = FakeClock()
    transport = FakeTransport(failure, FakeResponse())
    assert client(tmp_path, transport, clock).get(URL).body == BODY
    assert transport.calls == 2 and clock.sleeps == [1.0]


def test_a_timeout_while_reading_the_body_is_retried(tmp_path):
    class SlowBody(FakeResponse):
        def read(self, amt=-1):
            raise TimeoutError("read timed out")

    transport = FakeTransport(SlowBody(), FakeResponse())
    assert client(tmp_path, transport).get(URL).body == BODY
    assert transport.calls == 2


def test_dns_failures_are_not_retried(tmp_path):
    transport = FakeTransport(urllib.error.URLError(OSError("nodename nor servname provided")))
    with pytest.raises(FetchError, match="nodename"):
        client(tmp_path, transport).get(URL)
    assert transport.calls == 1


def test_429_honors_retry_after_seconds(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(http_error(429, Retry_After="7"), FakeResponse())
    client(tmp_path, transport, clock).get(URL)
    assert clock.sleeps == [7.0]


def test_503_honors_retry_after_as_a_date(tmp_path):
    clock = FakeClock()
    when = format_datetime(datetime.fromtimestamp(clock.now + 30, tz=UTC), usegmt=True)
    transport = FakeTransport(http_error(503, Retry_After=when), FakeResponse())
    client(tmp_path, transport, clock).get(URL)
    assert clock.sleeps == [30.0]


def test_a_retry_after_too_long_to_wait_gives_up(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(http_error(429, Retry_After="3600"), FakeResponse())
    with pytest.raises(HttpStatusError, match="wait 3600s") as caught:
        client(tmp_path, transport, clock, max_retry_after=120).get(URL)
    assert caught.value.status == 429
    assert str(caught.value).count(URL) == 1
    assert transport.calls == 1 and clock.sleeps == []


def test_parse_retry_after():
    now = 1_800_000_000.0
    later = format_datetime(datetime.fromtimestamp(now + 90, tz=UTC), usegmt=True)
    earlier = format_datetime(datetime.fromtimestamp(now - 90, tz=UTC), usegmt=True)
    assert parse_retry_after("120") == 120.0
    assert parse_retry_after(" 5 ") == 5.0
    assert parse_retry_after(later, now=now) == 90.0
    assert parse_retry_after(earlier, now=now) == 0.0
    assert parse_retry_after("soon") is None
    assert parse_retry_after("-1") is None
    assert parse_retry_after(None) is None


# Body: gzip and size limit ---------------------------------------------------------


def test_gzip_responses_are_decompressed(tmp_path):
    payload = json.dumps({"jobs": [{"id": 1}]}).encode()
    transport = FakeTransport(FakeResponse(gzip.compress(payload), Content_Encoding="gzip"))
    assert client(tmp_path, transport).get_json(URL) == {"jobs": [{"id": 1}]}


def test_broken_gzip_is_an_error(tmp_path):
    transport = FakeTransport(FakeResponse(b"not gzip", Content_Encoding="gzip"))
    with pytest.raises(FetchError, match="decompress"):
        client(tmp_path, transport).get(URL)


def test_unknown_encodings_are_refused(tmp_path):
    transport = FakeTransport(FakeResponse(b"x", Content_Encoding="br"))
    with pytest.raises(FetchError, match="encoding"):
        client(tmp_path, transport).get(URL)


def test_declared_length_over_the_limit_is_refused(tmp_path):
    transport = FakeTransport(FakeResponse(b"x" * 10, Content_Length="5000"))
    with pytest.raises(TooLarge):
        client(tmp_path, transport, max_bytes=1000).get(URL)


def test_streamed_body_over_the_limit_is_refused(tmp_path):
    transport = FakeTransport(FakeResponse(b"x" * 1001))
    with pytest.raises(TooLarge):
        client(tmp_path, transport, max_bytes=1000).get(URL)
    assert client(tmp_path / "b", FakeTransport(FakeResponse(b"x" * 1000)), max_bytes=1000).get(
        URL
    ).body == (b"x" * 1000)


def test_gzip_that_inflates_past_the_limit_is_refused(tmp_path):
    bomb = gzip.compress(b"\0" * 100_000)
    assert len(bomb) < 1000
    transport = FakeTransport(FakeResponse(bomb, Content_Encoding="gzip"))
    with pytest.raises(TooLarge, match="decompressed"):
        client(tmp_path, transport, max_bytes=1000).get(URL)


def test_too_large_responses_are_not_retried(tmp_path):
    transport = FakeTransport(FakeResponse(b"x" * 2000))
    with pytest.raises(TooLarge):
        client(tmp_path, transport, max_bytes=1000).get(URL)
    assert transport.calls == 1


# Rate limiting and concurrency ------------------------------------------------------


def test_host_spacing_gives_each_thread_its_own_slot():
    # Time stands still, so every wait is the slot it reserved.
    sleeps: list[float] = []
    lock = threading.Lock()

    def sleep(seconds):
        with lock:
            sleeps.append(seconds)

    spacing = HostSpacing(0.5, monotonic=lambda: 100.0, sleep=sleep)
    threads = [threading.Thread(target=spacing.wait, args=("a.example",)) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # The first goes at once; the rest are queued half a second apart.
    assert sorted(sleeps) == [0.5 * n for n in range(1, 8)]
    spacing.wait("b.example")  # other hosts don't queue behind it
    assert len(sleeps) == 7


def test_host_spacing_pause_holds_the_host():
    sleeps: list[float] = []
    spacing = HostSpacing(0.5, monotonic=lambda: 100.0, sleep=sleeps.append)
    spacing.pause("a.example", 10)
    spacing.wait("a.example")
    spacing.wait("a.example")
    assert sleeps == [10, 10.5]


def test_requests_to_one_host_are_spaced_in_real_time(tmp_path):
    stamps: list[float] = []
    lock = threading.Lock()

    def transport(request, timeout):
        with lock:
            stamps.append(time.monotonic())
        return FakeResponse()

    interval = 0.05
    http_client = HttpClient(None, transport=transport, min_interval=interval)
    urls = [f"https://api.example.com/jobs/{n}" for n in range(5)]
    started = time.monotonic()
    results = http_client.fetch_many(urls, workers=5)
    assert all(result.ok for result in results)
    # Each request gets its own slot, one interval after the last. A thread can
    # wake late, so gaps between actual sends vary, but no request can go out
    # before its slot: the fifth can't start until four intervals have passed.
    assert max(stamps) - started >= 4 * interval, stamps


def test_fetch_many_keeps_order_and_reports_errors_per_item(tmp_path):
    def answer(request):
        if request.full_url.endswith("missing"):
            return http_error(404)
        if request.full_url.endswith("broken"):
            return ValueError("bug in a transport")
        return FakeResponse(request.full_url.encode())

    http_client = client(tmp_path, FakeTransport(answer))
    urls = [f"https://{name}.example.com/{name}" for name in ("ok", "missing", "broken", "fine")]
    results = http_client.fetch_many(urls)
    assert [result.url for result in results] == urls
    assert [result.ok for result in results] == [True, False, False, True]
    assert results[0].response.body == urls[0].encode()
    assert isinstance(results[1].error, NotFound)
    assert isinstance(results[2].error, ValueError)
    assert http_client.fetch_many([]) == []


def test_fetch_many_bounds_the_worker_pool(tmp_path):
    active, peak = 0, 0
    lock = threading.Lock()

    def transport(request, timeout):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return FakeResponse()

    http_client = HttpClient(None, transport=transport, min_interval=0)
    urls = [f"https://host{n}.example.com/" for n in range(12)]
    assert all(result.ok for result in http_client.fetch_many(urls, workers=3))
    assert 1 < peak <= 3


def test_a_429_pauses_the_whole_host(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(http_error(429, Retry_After="5"), FakeResponse())
    http_client = client(tmp_path, transport, clock, min_interval=1.0)
    http_client.get(URL)
    # The next request to the same host waits for the spacing after the pause.
    http_client.get(URL + "&page=2")
    assert clock.sleeps == [5.0, 1.0]


# TLS ------------------------------------------------------------------------------


class FakeContext:
    def __init__(self, roots: int = 0, accept_cadata: bool = True) -> None:
        self.roots = roots
        self.accept_cadata = accept_cadata
        self.loaded: list[str] = []

    def cert_store_stats(self):
        return {"x509_ca": self.roots, "crl": 0, "x509": self.roots}

    def load_verify_locations(self, cafile=None, capath=None, cadata=None):
        if not self.accept_cadata:
            raise ssl.SSLError("bad PEM")
        self.loaded.append(cadata)
        self.roots += cadata.count("BEGIN CERTIFICATE")


def paths(capath=None) -> Callable[[], ssl.DefaultVerifyPaths]:
    return lambda: ssl.DefaultVerifyPaths(None, capath, "SSL_CERT_FILE", None, "SSL_CERT_DIR", None)


PEM = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n" * 2


def never():
    raise AssertionError("the macOS roots shouldn't be read")


def test_tls_uses_the_default_context_when_it_has_roots():
    context = FakeContext(roots=140)
    chosen = make_ssl_context(
        create=lambda: context, verify_paths=paths(), platform="darwin", system_roots=never
    )
    assert chosen is context and context.loaded == []


def test_tls_counts_a_hashed_cert_directory_as_roots(tmp_path):
    (tmp_path / "1a2b3c4d.0").write_text("cert")
    context = FakeContext(roots=0)
    chosen = make_ssl_context(
        create=lambda: context,
        verify_paths=paths(str(tmp_path)),
        platform="linux",
        system_roots=never,
    )
    assert chosen is context


def test_tls_falls_back_to_macos_system_roots():
    context = FakeContext(roots=0)
    chosen = make_ssl_context(
        create=lambda: context,
        verify_paths=paths(),
        platform="darwin",
        system_roots=lambda: PEM,
    )
    assert chosen is context and context.loaded == [PEM]


@pytest.mark.parametrize(
    ("platform", "roots", "context"),
    [
        ("darwin", lambda: None, FakeContext()),
        ("darwin", lambda: PEM, FakeContext(accept_cadata=False)),
        ("linux", never, FakeContext()),
        ("win32", never, FakeContext()),
    ],
)
def test_tls_without_roots_explains_the_fix(platform, roots, context):
    with pytest.raises(TlsSetupError, match=r"Install Certificates\.command"):
        make_ssl_context(
            create=lambda: context, verify_paths=paths(), platform=platform, system_roots=roots
        )


def test_the_real_tls_context_verifies():
    # No network: this only builds the context from what's installed.
    context = make_ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def test_certificate_failures_are_tls_errors_and_not_retried(tmp_path):
    failure = urllib.error.URLError(ssl.SSLCertVerificationError("unable to get local issuer"))
    transport = FakeTransport(failure)
    with pytest.raises(TlsError, match="certificate"):
        client(tmp_path, transport).get(URL)
    assert transport.calls == 1


def test_tls_is_only_set_up_when_the_network_is_needed(tmp_path, monkeypatch):
    clock = FakeClock()
    client(tmp_path, FakeTransport(FakeResponse()), clock).get(URL)

    def no_tls():
        raise TlsSetupError("no roots")

    monkeypatch.setattr(http, "make_ssl_context", no_tls)
    cached = HttpClient(
        tmp_path / "cache", clock=clock.time, monotonic=clock.monotonic, sleep=clock.sleep
    )
    assert cached.get(URL).from_cache
    with pytest.raises(TlsSetupError):
        cached.get(URL + "&other")


def test_a_browser_check_is_not_retried(tmp_path):
    transport = FakeTransport(http_error(429, cf_mitigated="challenge"))
    http_client = client(tmp_path, transport)
    with pytest.raises(HttpStatusError, match="browser check"):
        http_client.get(URL)
    assert len(transport.requests) == 1


# --- Public https hosts only ----------------------------------------------------------

PUBLIC = "151.101.1.1"


def resolver(table):
    def resolve(host, port):
        return table[host]

    return resolve


@pytest.mark.parametrize(
    ("address", "public"),
    [
        (PUBLIC, True),
        ("2606:4700::1111", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1%en0", False),
        ("fd00::1", False),
        ("::ffff:127.0.0.1", False),
        ("2002:7f00:1::", False),
        ("not an address", False),
    ],
)
def test_only_public_addresses_count(address, public):
    assert http.is_public(address) is public


def test_a_loopback_server_gets_no_request(tmp_path):
    # A board URL pointing at this machine must never be fetched.
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.setblocking(False)
    port = listener.getsockname()[1]
    try:
        transport = http.urllib_transport(ssl.create_default_context())
        fetcher = HttpClient(tmp_path, transport=transport)
        for host in ("127.0.0.1", "localhost"):
            with pytest.raises(http.UnsafeAddress, match="isn't a public address"):
                fetcher.get(f"https://{host}:{port}/redir?leak=Avery+Quinn")
        with pytest.raises(BlockingIOError):
            listener.accept()
    finally:
        listener.close()


def test_a_redirect_to_plain_http_is_refused():
    handler = http._HttpsOnlyRedirect()
    request = urllib.request.Request("https://jobs.example.com/redir")
    internal = "http://127.0.0.1:8765/internal-admin?token=abc"
    with pytest.raises(http.UnsafeAddress, match="isn't https"):
        handler.redirect_request(request, io.BytesIO(), 302, "Found", {}, internal)
    followed = handler.redirect_request(
        request, io.BytesIO(), 302, "Found", {}, "https://boards.example.com/jobs"
    )
    assert followed.full_url == "https://boards.example.com/jobs"


def test_the_opener_follows_redirects_only_through_the_checks():
    opener = http.public_opener(ssl.create_default_context())
    kinds = [type(h) for h in opener.handlers]
    assert http._HttpsOnlyRedirect in kinds
    assert urllib.request.HTTPRedirectHandler not in kinds
    assert urllib.request.HTTPSHandler not in kinds
    with pytest.raises(http.UnsafeAddress, match="only https"):
        opener.open("http://127.0.0.1:8765/internal-admin", timeout=1)


@pytest.mark.parametrize(
    "addresses", [["192.168.1.1"], [PUBLIC, "10.0.0.1"], ["::ffff:10.0.0.1"], []]
)
def test_a_private_https_host_is_refused_before_connecting(monkeypatch, addresses):
    # A redirect to https on a private address goes through this same opener.
    def no_connection(*args, **kwargs):
        raise AssertionError("connected")

    monkeypatch.setattr(socket, "create_connection", no_connection)
    opener = http.public_opener(
        ssl.create_default_context(), resolver({"internal.example.com": addresses})
    )
    with pytest.raises(http.UnsafeAddress):
        opener.open("https://internal.example.com/admin", timeout=1)


def test_the_connection_uses_the_address_it_checked(monkeypatch):
    # Dialing the checked address, not the name, defeats DNS rebinding.
    dialed = []

    def refuse(address, *args, **kwargs):
        dialed.append(address)
        raise ConnectionRefusedError("refused")

    monkeypatch.setattr(socket, "create_connection", refuse)
    opener = http.public_opener(
        ssl.create_default_context(), resolver({"jobs.example.com": [PUBLIC]})
    )
    with pytest.raises(urllib.error.URLError):
        opener.open("https://jobs.example.com/", timeout=1)
    assert dialed == [(PUBLIC, 443)]


def test_a_proxied_request_checks_the_target_host():
    opener = http.public_opener(
        ssl.create_default_context(), resolver({"internal.example.com": ["10.0.0.5"]})
    )
    request = urllib.request.Request("https://internal.example.com/")
    request.set_proxy("proxy.example.com:3128", "https")
    with pytest.raises(http.UnsafeAddress, match=r"10\.0\.0\.5"):
        opener.open(request, timeout=1)


def test_missing_root_certificates_are_a_user_error():
    from jobsearch.errors import JobsearchError

    assert issubclass(http.TlsSetupError, JobsearchError)
