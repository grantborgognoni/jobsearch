"""The HTTP client every fetch goes through.

It's polite to the job boards and tolerant of their bad moments:

- An honest user agent naming the project.
- A disk cache keyed by URL, plus the body for a POST. Entries are fresh for
  `DEFAULT_TTL` and served stale, up to `DEFAULT_MAX_STALE`, when a refresh
  fails.
- A minimum interval between requests to the same host, shared by every thread.
- Retries with exponential backoff on 429, 5xx and timeouts, honoring
  `Retry-After`. A 404 raises `NotFound` at once: it usually means a wrong
  board token, and retrying won't fix that.
- gzip, and a limit on response size, checked after decompression too.
- TLS that always verifies. See `make_ssl_context` for where root certificates
  come from.
- Public hosts only, over https only, redirects included. A careers link
  someone else wrote can't point a fetch at the user's router or at a service
  on their own machine. See `public_opener`.

The network, the clocks and sleeping are all injectable, so tests never touch
the network or wait.
"""

from __future__ import annotations

import contextlib
import email.utils
import hashlib
import http.client
import ipaddress
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from jobsearch import __version__
from jobsearch.errors import JobsearchError
from jobsearch.files import write_atomic

USER_AGENT = f"jobsearch/{__version__} (+https://github.com/grantborgognoni/jobsearch)"

# Postings change a few times a day at most, and seeing a new one a few hours
# late costs nothing. Six hours lets a user rerun a search, or several in one
# sitting, without refetching every board, while a morning and an evening run
# still see fresh data.
DEFAULT_TTL = 6 * 60 * 60
# A stale copy beats nothing when a board is briefly down, but a week-old list
# offers jobs that have likely closed, so older entries are not served.
DEFAULT_MAX_STALE = 7 * 24 * 60 * 60
# Requests to one host start at least this far apart. Many companies share a
# board's API host, so this is what keeps a large search polite: two requests a
# second to a CDN-backed public API is light, and 100 companies still take under
# a minute.
DEFAULT_MIN_INTERVAL = 0.5
DEFAULT_TIMEOUT = 30.0
DEFAULT_RETRIES = 3  # so up to four attempts
DEFAULT_BACKOFF = 1.0  # seconds before the first retry, doubling each time
MAX_BACKOFF = 30.0
# A server asking for a longer pause than this is not retried in this run.
MAX_RETRY_AFTER = 120.0
# The largest board responses seen are around 15 MB uncompressed. This leaves
# room for growth while stopping a runaway or malicious response.
DEFAULT_MAX_BYTES = 50 * 1024 * 1024
DEFAULT_WORKERS = 8

_CHUNK = 64 * 1024
_MACOS_ROOTS = "/System/Library/Keychains/SystemRootCertificates.keychain"
TLS_FIX = (
    "Python can't find any root certificates to verify HTTPS connections. "
    "If you installed Python from python.org on macOS, run 'Install Certificates.command' "
    "in its folder under /Applications. On Linux, install your distribution's "
    "ca-certificates package. Or point SSL_CERT_FILE at a PEM bundle of trusted roots."
)


class FetchError(Exception):
    """A URL couldn't be fetched."""

    def __init__(self, url: str, message: str) -> None:
        super().__init__(f"{url}: {message}")
        self.url = url


class NotFound(FetchError):
    """404. For a job board this usually means the board token is wrong."""

    status = 404

    def __init__(self, url: str) -> None:
        super().__init__(url, "not found (404). Check the board token.")


class HttpStatusError(FetchError):
    def __init__(self, url: str, status: int, message: str | None = None) -> None:
        super().__init__(url, message or f"HTTP {status}")
        self.status = status


class BrowserCheck(HttpStatusError):
    """The site answered with a bot check that only a browser can pass."""


class TooLarge(FetchError):
    pass


class TlsError(FetchError):
    pass


class UnsafeAddress(FetchError):
    """The URL leads somewhere a fetch must not go: plain http, or a non-public address."""


class TlsSetupError(JobsearchError):
    """No root certificates are available, so HTTPS can't be verified."""


@dataclass(frozen=True)
class Response:
    url: str
    body: bytes
    fetched_at: float  # epoch seconds when it came from the network
    from_cache: bool = False
    # True when a refresh failed and this is an older copy. `error` says why.
    stale: bool = False
    error: FetchError | None = None

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise FetchError(self.url, f"response isn't valid JSON: {error}") from error


@dataclass(frozen=True)
class Result:
    """One item of `fetch_many`: a response, or the error that stopped it."""

    url: str
    response: Response | None = None
    error: Exception | None = None

    @property
    def ok(self) -> bool:
        return self.response is not None


class RawResponse(Protocol):
    """What a transport returns. urllib's responses fit."""

    status: int
    headers: Any  # anything with .get(name)

    def read(self, amt: int = ..., /) -> bytes: ...

    def close(self) -> None: ...


# Sends one request and returns the response, raising urllib.error.HTTPError for
# error statuses as urllib does. Tests pass a fake.
Transport = Callable[[urllib.request.Request, float], RawResponse]


# --- TLS -----------------------------------------------------------------------


def _has_roots(context: ssl.SSLContext, paths: ssl.DefaultVerifyPaths) -> bool:
    if context.cert_store_stats().get("x509_ca", 0) > 0:
        return True
    # OpenSSL loads certificates from a hashed directory only on demand, so
    # Linux systems that use one report no certificates up front.
    capath = paths.capath
    return bool(capath and os.path.isdir(capath) and any(os.scandir(capath)))


def macos_system_roots() -> str | None:
    """The macOS system root certificates as PEM, or None if unavailable."""
    try:
        result = subprocess.run(
            ["/usr/bin/security", "find-certificate", "-a", "-p", _MACOS_ROOTS],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    pem = result.stdout if result.returncode == 0 else ""
    return pem if "BEGIN CERTIFICATE" in pem else None


def make_ssl_context(
    *,
    create: Callable[[], ssl.SSLContext] = ssl.create_default_context,
    verify_paths: Callable[[], ssl.DefaultVerifyPaths] = ssl.get_default_verify_paths,
    platform: str = sys.platform,
    system_roots: Callable[[], str | None] = macos_system_roots,
) -> ssl.SSLContext:
    """A verifying TLS context with root certificates.

    The default context comes first. Python from python.org on macOS ships
    without root certificates, so when the default has none there, the macOS
    system roots are loaded instead. Otherwise this raises `TlsSetupError` with
    the fix. Verification is never turned off.
    """
    context = create()
    if _has_roots(context, verify_paths()):
        return context
    if platform == "darwin":
        pem = system_roots()
        if pem:
            try:
                context.load_verify_locations(cadata=pem)
            except (ssl.SSLError, ValueError):
                pass
            else:
                if context.cert_store_stats().get("x509_ca", 0) > 0:
                    return context
    raise TlsSetupError(TLS_FIX)


# --- Rate limiting -------------------------------------------------------------


class HostSpacing:
    """Keeps requests to one host at least `interval` seconds apart, across threads.

    `slow` maps a domain to a longer interval shared by all its subdomains, for
    a service that rate-limits across them, such as one subdomain per employer.

    Each caller reserves the next free slot under a lock, then sleeps outside it
    until its slot, so threads queue up in order instead of polling.
    """

    def __init__(
        self,
        interval: float,
        *,
        slow: Mapping[str, float] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = interval
        self.slow = dict(slow or {})
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}

    def _slot(self, host: str) -> tuple[str, float]:
        """The key requests to `host` queue under, and their interval."""
        for domain, interval in self.slow.items():
            if host == domain or host.endswith("." + domain):
                return domain, interval
        return host, self.interval

    def wait(self, host: str) -> None:
        key, interval = self._slot(host)
        with self._lock:
            now = self._monotonic()
            start = max(now, self._next.get(key, now))
            self._next[key] = start + interval
        if start > now:
            self._sleep(start - now)

    def pause(self, host: str, seconds: float) -> None:
        """Hold every request to `host` for `seconds`, as after a 429."""
        key, _ = self._slot(host)
        with self._lock:
            until = self._monotonic() + seconds
            self._next[key] = max(self._next.get(key, until), until)


# --- Cache ---------------------------------------------------------------------


class DiskCache:
    """Response bodies on disk, one file per URL, or per URL and body for a POST.

    Each file is a JSON header line, then the body. The header stores the key,
    which for a GET is the URL.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)

    def _path(self, url: str) -> Path:
        return self.folder / f"{hashlib.sha256(url.encode('utf-8')).hexdigest()}.cache"

    def get(self, url: str) -> Response | None:
        try:
            data = self._path(url).read_bytes()
            header_line, _, body = data.partition(b"\n")
            header = json.loads(header_line)
            # Guards against a hash collision or a hand-edited file.
            if header.get("url") != url:
                return None
            return Response(url, body, float(header["fetched_at"]), from_cache=True)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put(self, response: Response, key: str | None = None) -> None:
        key = response.url if key is None else key
        self.folder.mkdir(parents=True, exist_ok=True)
        header = json.dumps({"url": key, "fetched_at": response.fetched_at})
        write_atomic(self._path(key), header.encode("utf-8") + b"\n" + response.body)


# --- Client --------------------------------------------------------------------


class _Retry(Exception):
    """A failure worth retrying, carrying the error to raise if retries run out."""

    def __init__(self, error: FetchError, retry_after: float | None = None) -> None:
        super().__init__(str(error))
        self.error = error
        self.retry_after = retry_after


class HttpClient:
    """Fetches URLs politely, with a cache. Safe to share across threads."""

    def __init__(
        self,
        cache_dir: Path | None = None,
        *,
        ttl: float = DEFAULT_TTL,
        max_stale: float = DEFAULT_MAX_STALE,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        slow_hosts: Mapping[str, float] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
        backoff: float = DEFAULT_BACKOFF,
        max_retry_after: float = MAX_RETRY_AFTER,
        max_bytes: int = DEFAULT_MAX_BYTES,
        user_agent: str = USER_AGENT,
        transport: Transport | None = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cache = DiskCache(cache_dir) if cache_dir is not None else None
        self.ttl = ttl
        self.max_stale = max_stale
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self.max_retry_after = max_retry_after
        self.max_bytes = max_bytes
        self.user_agent = user_agent
        self.spacing = HostSpacing(min_interval, slow=slow_hosts, monotonic=monotonic, sleep=sleep)
        self._clock = clock
        self._transport = transport
        self._transport_lock = threading.Lock()

    def get(self, url: str) -> Response:
        """The body at `url`, from the cache when fresh.

        Raises `NotFound` on 404 and `FetchError` on other failures, unless a
        stale cached copy can be served instead.
        """
        return self._request(url, None)

    def get_json(self, url: str) -> Any:
        return self.get(url).json()

    def post(self, url: str, payload: Any) -> Response:
        """POST `payload` as JSON, with the same cache, spacing and retries as `get`.

        Only for POSTs that read, such as a search API that takes its query as a
        JSON body: caching and retrying would be wrong for one that changes
        something. The cache key is the URL plus the body, so each page of a
        paged search is cached on its own.
        """
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self._request(url, body)

    def post_json(self, url: str, payload: Any) -> Any:
        return self.post(url, payload).json()

    def fetch_many(self, urls: Iterable[str], *, workers: int = DEFAULT_WORKERS) -> list[Result]:
        """Fetch every URL with at most `workers` at once, in input order.

        Each result holds a response or the error that stopped it, so one
        failing company doesn't sink the batch.
        """
        urls = list(urls)

        def one(url: str) -> Result:
            try:
                return Result(url, response=self.get(url))
            except Exception as error:  # reported per item, never swallowed
                return Result(url, error=error)

        if not urls:
            return []
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(urls)))) as pool:
            return list(pool.map(one, urls))

    def _request(self, url: str, body: bytes | None) -> Response:
        key = url if body is None else f"POST {url} {body.decode('utf-8')}"
        cached = self.cache.get(key) if self.cache else None
        if cached:
            cached = replace(cached, url=url)
        age = self._clock() - cached.fetched_at if cached else None
        if cached and 0 <= age < self.ttl:
            return cached
        try:
            response = self._fetch(url, body)
        except NotFound:
            raise
        except FetchError as error:
            if cached and age < self.max_stale:
                return replace(cached, stale=True, error=error)
            raise
        if self.cache:
            # A full or read-only disk shouldn't fail the fetch.
            with contextlib.suppress(OSError):
                self.cache.put(response, key)
        return response

    def _fetch(self, url: str, body: bytes | None = None) -> Response:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise FetchError(url, "only https URLs are fetched")
        host = parts.hostname.lower()
        attempt = 0
        while True:
            self.spacing.wait(host)
            try:
                return self._once(url, body)
            except _Retry as retry:
                if attempt >= self.retries:
                    raise retry.error from None
                delay = retry.retry_after
                if delay is None:
                    delay = min(self.backoff * 2**attempt, MAX_BACKOFF)
                elif delay > self.max_retry_after:
                    status = getattr(retry.error, "status", 0)
                    raise HttpStatusError(
                        url, status, f"HTTP {status}, and the server asked to wait {delay:.0f}s"
                    ) from None
                # Pausing the host, not just this thread, keeps the other
                # workers from hammering a server that just asked us to back off.
                self.spacing.pause(host, delay)
                attempt += 1

    def _once(self, url: str, body: bytes | None = None) -> Response:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            url, data=body, headers=headers, method="GET" if body is None else "POST"
        )
        try:
            raw = self._get_transport()(request, self.timeout)
        except urllib.error.HTTPError as error:
            error.close()
            raise self._status_error(url, error.code, error.headers) from None
        except urllib.error.URLError as error:
            raise self._network_error(url, error.reason) from error
        except (TimeoutError, ConnectionError, http.client.HTTPException) as error:
            raise self._network_error(url, error) from error
        try:
            if raw.status >= 300:
                raise self._status_error(url, raw.status, raw.headers)
            body = self._read_body(url, raw)
        except (TimeoutError, ConnectionError, http.client.HTTPException) as error:
            raise self._network_error(url, error) from error
        finally:
            raw.close()
        return Response(url, body, self._clock())

    def _status_error(self, url: str, status: int, headers: Any) -> Exception:
        if status == 404:
            return NotFound(url)
        if (headers.get("cf-mitigated") or "").lower() == "challenge":
            # A bot check that a script can't pass. Retrying only adds load and
            # looks worse to the site, so report it at once.
            return BrowserCheck(url, status, f"HTTP {status}: the site asked for a browser check")
        if status == 429 or 500 <= status < 600:
            wait = parse_retry_after(headers.get("Retry-After"), now=self._clock())
            return _Retry(HttpStatusError(url, status), wait)
        return HttpStatusError(url, status)

    def _network_error(self, url: str, reason: Any) -> Exception:
        if isinstance(reason, ssl.SSLCertVerificationError):
            return TlsError(url, f"couldn't verify the server's certificate: {reason}")
        # Timeouts, resets and truncated responses are usually momentary.
        if isinstance(reason, TimeoutError | ConnectionError | http.client.HTTPException):
            detail = str(reason) or type(reason).__name__
            return _Retry(FetchError(url, f"network error: {detail}"))
        return FetchError(url, f"network error: {reason}")

    def _read_body(self, url: str, raw: RawResponse) -> bytes:
        length = raw.headers.get("Content-Length")
        if length and length.isdigit() and int(length) > self.max_bytes:
            raise TooLarge(url, f"response is {int(length)} bytes, over the {self.max_bytes} limit")
        chunks, total = [], 0
        while chunk := raw.read(_CHUNK):
            total += len(chunk)
            if total > self.max_bytes:
                raise TooLarge(url, f"response is over the {self.max_bytes} byte limit")
            chunks.append(chunk)
        body = b"".join(chunks)
        encoding = (raw.headers.get("Content-Encoding") or "").lower()
        if encoding == "gzip":
            body = self._gunzip(url, body)
        elif encoding not in ("", "identity"):
            raise FetchError(url, f"unexpected content encoding {encoding!r}")
        return body

    def _gunzip(self, url: str, data: bytes) -> bytes:
        # Decompress with a cap, so a small gzip bomb can't fill memory.
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            body = inflater.decompress(data, self.max_bytes + 1)
        except zlib.error as error:
            raise FetchError(url, f"couldn't decompress the gzip response: {error}") from error
        if len(body) > self.max_bytes or inflater.unconsumed_tail:
            raise TooLarge(url, f"decompressed response is over the {self.max_bytes} byte limit")
        return body

    def _get_transport(self) -> Transport:
        # Built on first use, so cache hits never need TLS set up.
        with self._transport_lock:
            if self._transport is None:
                self._transport = urllib_transport(make_ssl_context())
            return self._transport


# --- Public hosts only --------------------------------------------------------


# Returns the IP addresses a host name resolves to. Tests pass a fake.
Resolver = Callable[[str, int], list[str]]


def system_resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise FetchError(f"https://{host}", f"couldn't look up the host: {error}") from None
    return [str(info[4][0]) for info in infos]


def is_public(address: str) -> bool:
    """Whether an IP address is on the public internet."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # An IPv4 address wrapped in IPv6 reaches the IPv4 host.
        ip = ip.ipv4_mapped or ip.sixtofour or ip
    return ip.is_global and not ip.is_multicast


def public_addresses(host: str, port: int, resolve: Resolver = system_resolve) -> list[str]:
    """The addresses for `host`, refusing it if any of them isn't public.

    One private answer is enough to refuse, since the connection could use it.
    """
    addresses = resolve(host, port)
    if not addresses:
        raise UnsafeAddress(f"https://{host}", "the host has no addresses")
    for address in addresses:
        if not is_public(address):
            raise UnsafeAddress(
                f"https://{host}",
                f"{host} is at {address}, which isn't a public address, so it isn't fetched",
            )
    return addresses


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    """Connects only to a checked public address, the one it resolved itself.

    Resolving and connecting in one place means a name can't answer with a
    public address for the check and a private one for the connection.
    """

    def __init__(self, *args: Any, resolve: Resolver, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._resolve = resolve

    def connect(self) -> None:
        # Through a proxy, the socket goes to the proxy. The target's name was
        # checked before the request; the proxy does its own resolving.
        if self._tunnel_host is None:
            self._create_connection = self._connect_public
        super().connect()

    def _connect_public(
        self, address: tuple[str, int], timeout: Any = None, source_address: Any = None
    ) -> socket.socket:
        host, port = address
        error: OSError | None = None
        for ip in public_addresses(host, port, self._resolve):
            try:
                return socket.create_connection((ip, port), timeout, source_address)
            except OSError as failed:
                error = failed
        raise error or OSError(f"couldn't connect to {host}")


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, context: ssl.SSLContext, resolve: Resolver) -> None:
        super().__init__(context=context)
        self._resolve = resolve

    def https_open(self, req: urllib.request.Request) -> Any:
        tunnel = getattr(req, "_tunnel_host", None)
        if tunnel:
            parts = urlsplit(f"//{tunnel}")
            public_addresses(parts.hostname or "", parts.port or 443, self._resolve)

        def connection(host: str, **kwargs: Any) -> _PublicHTTPSConnection:
            return _PublicHTTPSConnection(host, resolve=self._resolve, **kwargs)

        return self.do_open(connection, req, context=self._context)


class _NoPlainHttp(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        raise UnsafeAddress(req.full_url, "only https URLs are fetched")


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        if urlsplit(newurl).scheme.lower() != "https":
            fp.close()
            raise UnsafeAddress(
                req.full_url, f"it redirects to {newurl}, which isn't https, so it isn't followed"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def public_opener(
    context: ssl.SSLContext, resolve: Resolver = system_resolve
) -> urllib.request.OpenerDirector:
    """An opener for https on public hosts only, for the first request and every redirect."""
    return urllib.request.build_opener(
        _PublicHTTPSHandler(context, resolve), _NoPlainHttp(), _HttpsOnlyRedirect()
    )


def urllib_transport(context: ssl.SSLContext, resolve: Resolver = system_resolve) -> Transport:
    opener = public_opener(context, resolve)

    def send(request: urllib.request.Request, timeout: float) -> RawResponse:
        return opener.open(request, timeout=timeout)

    return send


def parse_retry_after(value: str | None, *, now: float | None = None) -> float | None:
    """Seconds to wait from a Retry-After header: a number of seconds or an HTTP date."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None or when.tzinfo is None:
        return None
    return max(0.0, when.timestamp() - (time.time() if now is None else now))
