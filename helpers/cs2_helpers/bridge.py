"""HTTP client for the CS2MCP bridge (stdlib only; the only module that speaks HTTP).

Bridge facts this client is built around (bridge/CS2MCP.Bridge/HttpBridgeServer.cs):

* base URL is ``http://127.0.0.1:<port>`` (or ``localhost``); never send Origin/Referer;
* optional shared token comes from the ``CS2MCP_TOKEN`` environment variable and is sent
  as the ``X-CS2MCP-Token`` header on every request except ``/ping``; it is never logged;
* reads are GET; every state change is POST with all parameters in the query string;
* success is HTTP 200 + a JSON object; failures are 4xx/5xx + ``{"error": "..."}``;
* the bridge waits at most 10 s for the simulation thread and then answers
  ``503 {"error": "simulation thread did not respond within 10s ..."}``. A write that
  reaches that point (or whose connection dies after it was sent) may still take effect,
  so it is reported as :class:`BridgeUncertain` and must never be replayed automatically.

Error model
-----------
``BridgeError``        HTTP error response that is known to have been produced by the bridge
                       (GET: any non-200; POST: 4xx with a ``{"error": str}`` body). The
                       request was processed and rejected, so a write did NOT happen.
``BridgeUnreachable``  the connection could not be established (bridge not running), or a
                       GET could not be completed / decoded. Nothing was sent to the bridge.
``BridgeUncertain``    a POST was (possibly) written and the final outcome is unknown:
                       read timeout, connection reset, 5xx (including 503), or a 200 whose
                       body is not a JSON object. Stop and verify via read-only endpoints.
"""

from __future__ import annotations

import http.client
import json
import math
import os
import time
from urllib.parse import urlencode, urlsplit

DEFAULT_BRIDGE_URL = "http://127.0.0.1:8642"
BRIDGE_URL_ENV = "CS2_BRIDGE_URL"
TOKEN_ENV = "CS2MCP_TOKEN"
TOKEN_HEADER = "X-CS2MCP-Token"
USER_AGENT = "cs2-comayor-helpers"

DEFAULT_TIMEOUT_S = 30.0
CONNECT_RETRY_DELAY_S = 1.0
POLL_TIMEOUT_S = 10.0

_UNSET = object()


# --------------------------------------------------------------------------- errors


class BridgeError(Exception):
    """Structured bridge error response (the bridge answered with an error JSON)."""

    def __init__(self, status, error, *, path="", method="", kind="http"):
        self.status = int(status) if status is not None else None
        self.error = str(error)
        self.path = path
        self.method = method
        self.kind = kind
        super().__init__(f"{method} {path} -> HTTP {self.status}: {self.error}".strip())


class BridgeUnreachable(Exception):
    """Connection could not be established, or a read could not be completed."""

    def __init__(self, message, *, path="", method=""):
        self.message = str(message)
        self.path = path
        self.method = method
        super().__init__(self.message)


class BridgeUncertain(Exception):
    """A write request was (possibly) sent and its outcome is unknown. Never auto-replay."""

    def __init__(self, message, *, path="", method="", status=None):
        self.message = str(message)
        self.path = path
        self.method = method
        self.status = status
        super().__init__(self.message)


# --------------------------------------------------------------------------- helpers


def normalize_bridge_url(raw) -> str:
    """Validate and canonicalise a bridge base URL.

    Only ``http://127.0.0.1:<port>`` and ``http://localhost:<port>`` are accepted.
    Raises ``ValueError`` otherwise.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("bridge URL must be a non-empty string")
    text = raw.strip()
    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise ValueError(f"invalid bridge URL {raw!r}: {exc}") from None
    if parts.scheme != "http":
        raise ValueError(
            f"bridge URL must use http:// (got {raw!r}); only http://127.0.0.1:<port> or http://localhost:<port> is allowed"
        )
    if parts.username is not None or parts.password is not None:
        raise ValueError("bridge URL must not contain credentials")
    host = (parts.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError(
            f"bridge URL host must be 127.0.0.1 or localhost (got {host!r}); the bridge is loopback-only"
        )
    try:
        port = parts.port
    except ValueError:
        raise ValueError(f"bridge URL has an invalid port: {raw!r}") from None
    if port is None:
        raise ValueError("bridge URL must include an explicit port, e.g. http://127.0.0.1:8642")
    if not (1 <= port <= 65535):
        raise ValueError("bridge URL port is out of range")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("bridge URL must not contain a path, query or fragment")
    return f"http://{host}:{port}"


def _scalar_to_str(key, value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"parameter {key!r} must be a finite number")
        return repr(value)
    if isinstance(value, str):
        return value
    raise TypeError(f"parameter {key!r} has unsupported type {type(value).__name__}")


def encode_params(params) -> str:
    """Encode query parameters the way the bridge parses them.

    ``None`` values are omitted; booleans become ``true``/``false``; lists and tuples are
    joined with ``;`` (the bridge never reads repeated keys: tiles, exclude, xs, ...).
    """
    if not params:
        return ""
    items = []
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            items.append((str(key), ";".join(_scalar_to_str(key, v) for v in value if v is not None)))
        else:
            items.append((str(key), _scalar_to_str(key, value)))
    return urlencode(items, doseq=False)


def _extract_error(raw: bytes) -> str:
    try:
        body = json.loads(raw.decode("utf-8"))
        if isinstance(body, dict) and isinstance(body.get("error"), str):
            return body["error"]
    except Exception:
        pass
    text = raw.decode("utf-8", "replace").strip()
    return text[:500] if text else "(empty response body)"


# --------------------------------------------------------------------------- classification


def _text(err) -> str:
    return (getattr(err, "error", None) or str(err) or "").lower()


def is_busy(err) -> bool:
    """409 from a bridge tool that is occupied by another operation (wait + retry)."""
    return isinstance(err, BridgeError) and err.status == 409 and "operation is in progress" in _text(err)


def is_selection_busy(err) -> bool:
    """409 because the game's own selection tool is open (tile.buy): treat as busy."""
    return isinstance(err, BridgeError) and err.status == 409 and "game's own selection tool is open" in _text(err)


def is_tool_busy(err) -> bool:
    return is_busy(err) or is_selection_busy(err)


def is_validation_rejected(err) -> bool:
    """409 from game validation (overlap, water, steep terrain, ...): permanent for this geometry.

    The bridge prefixes differ by tool ("operation blocked by game validation (...)" for the
    placement/zone tool, "building the connection blocked by game validation (...)" for roads,
    "area reshape blocked by game validation (...)" for areas), so match the shared phrase.
    """
    return isinstance(err, BridgeError) and err.status == 409 and "blocked by game validation" in _text(err)


def is_no_city(err) -> bool:
    if not isinstance(err, BridgeError) or err.status != 409:
        return False
    text = _text(err)
    return "no city loaded" in text or "city entity not initialized" in text


def is_locked(err) -> bool:
    return isinstance(err, BridgeError) and err.status == 409 and "is locked (milestone not reached)" in _text(err)


def is_insufficient_funds(err) -> bool:
    """tile.buy refusal caused by money (the helper halves the batch and retries)."""
    return isinstance(err, BridgeError) and err.status == 409 and "not enough money" in _text(err)


def is_insufficient_permits(err) -> bool:
    return isinstance(err, BridgeError) and err.status == 409 and "permits" in _text(err) and "requested" in _text(err)


# --------------------------------------------------------------------------- client


class BridgeClient:
    """Small blocking HTTP client for the local CS2MCP bridge."""

    def __init__(
        self,
        base_url: str = DEFAULT_BRIDGE_URL,
        token=_UNSET,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        *,
        connect_retry_delay_s: float = CONNECT_RETRY_DELAY_S,
        poll_timeout_s: float = POLL_TIMEOUT_S,
    ):
        self.base_url = normalize_bridge_url(base_url)
        parts = urlsplit(self.base_url)
        # Both accepted host names mean the IPv4 loopback listener; dial 127.0.0.1 directly
        # so "localhost" cannot resolve to ::1 first and miss the bridge's TcpListener.
        self._host = "127.0.0.1"
        self._port = parts.port
        if token is _UNSET:
            env_token = os.environ.get(TOKEN_ENV)
            token = env_token.strip() if env_token and env_token.strip() else None
        self._token = token or None
        if not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be a positive finite number")
        self.timeout_s = float(timeout_s)
        if connect_retry_delay_s is None or connect_retry_delay_s < 0:
            connect_retry_delay_s = 0.0
        self.connect_retry_delay_s = float(connect_retry_delay_s)
        self.poll_timeout_s = float(poll_timeout_s) if poll_timeout_s and poll_timeout_s > 0 else self.timeout_s

    # -- introspection (never exposes the token) ------------------------------------------

    def __repr__(self):
        return f"BridgeClient(base_url={self.base_url!r}, timeout_s={self.timeout_s!r})"

    def poll_timeout(self, timeout_s=None) -> float:
        if timeout_s is not None:
            return float(timeout_s)
        return max(0.05, min(self.timeout_s, self.poll_timeout_s))

    def _scrub(self, text) -> str:
        text = str(text)
        if self._token:
            text = text.replace(self._token, "***")
        return text

    # -- transport ------------------------------------------------------------------------

    def _connect(self, method: str, path: str, timeout_s: float):
        """Open a TCP connection. Only connection-establishment failures retry (once)."""
        last_exc = None
        for attempt in range(2):
            conn = http.client.HTTPConnection(self._host, self._port, timeout=timeout_s)
            try:
                conn.connect()
                return conn
            except (OSError, http.client.HTTPException) as exc:  # refused, timed out, gaierror
                last_exc = exc
                try:
                    conn.close()
                except Exception:
                    pass
                if attempt == 0 and self.connect_retry_delay_s > 0:
                    time.sleep(self.connect_retry_delay_s)
                elif attempt == 0:
                    time.sleep(0)
        raise BridgeUnreachable(
            self._scrub(
                f"cannot connect to the CS2MCP bridge at {self.base_url} ({method} {path}): "
                f"{type(last_exc).__name__}: {last_exc}. Is the game running with the bridge mod enabled?"
            ),
            path=path,
            method=method,
        )

    def _send(self, method: str, path: str, params, timeout_s: float):
        if not isinstance(path, str) or not path.startswith("/"):
            raise ValueError("bridge path must start with '/'")
        timeout = float(timeout_s) if timeout_s is not None else self.timeout_s
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout_s must be a positive finite number")
        query = encode_params(params)
        target = path + ("?" + query if query else "")
        headers = {
            "Accept": "application/json",
            "Connection": "close",
            "User-Agent": USER_AGENT,
        }
        if self._token and path != "/ping":
            headers[TOKEN_HEADER] = self._token

        conn = self._connect(method, path, timeout)
        try:
            try:
                conn.request(method, target, body=None, headers=headers)
                resp = conn.getresponse()
                status = resp.status
                raw = resp.read()
            except (OSError, http.client.HTTPException) as exc:
                # The connection was established, so for a write the request may have been
                # received even though we never saw a response.
                if method == "GET":
                    raise BridgeUnreachable(
                        self._scrub(f"GET {path}: connection failed while reading the response: {type(exc).__name__}: {exc}"),
                        path=path,
                        method=method,
                    ) from exc
                raise BridgeUncertain(
                    self._scrub(
                        f"{method} {path}: connection failed after the request was sent "
                        f"({type(exc).__name__}: {exc}); the outcome is unknown"
                    ),
                    path=path,
                    method=method,
                ) from exc
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return status, raw

    def _decode_ok(self, raw: bytes):
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(body, dict):
            return None
        return body

    def _read_result(self, method: str, path: str, status: int, raw: bytes) -> dict:
        if status != 200:
            raise BridgeError(status, self._scrub(_extract_error(raw)), path=path, method=method)
        body = self._decode_ok(raw)
        if body is None:
            raise BridgeUnreachable(
                f"{method} {path}: HTTP 200 but the response is not a JSON object",
                path=path,
                method=method,
            )
        return body

    def _write_result(self, method: str, path: str, status: int, raw: bytes) -> dict:
        if status == 200:
            body = self._decode_ok(raw)
            if body is None:
                raise BridgeUncertain(
                    f"{method} {path}: HTTP 200 but the response is not a JSON object; the outcome is unknown",
                    path=path,
                    method=method,
                    status=200,
                )
            return body
        if 400 <= status < 500:
            body = self._decode_ok(raw)
            if body is not None and isinstance(body.get("error"), str):
                # Processed and rejected: the write did not happen.
                raise BridgeError(status, self._scrub(body["error"]), path=path, method=method)
            raise BridgeUncertain(
                self._scrub(f"{method} {path}: HTTP {status} with an unrecognised error body; the outcome is unknown"),
                path=path,
                method=method,
                status=status,
            )
        # 5xx (including 503 "simulation thread did not respond within 10s") and anything else.
        reason = _extract_error(raw)
        raise BridgeUncertain(
            self._scrub(
                f"{method} {path}: HTTP {status}: {reason} -- the bridge may still apply this operation; "
                "the outcome is unknown"
            ),
            path=path,
            method=method,
            status=status,
        )

    # -- public API -----------------------------------------------------------------------

    def get(self, path: str, params=None, *, timeout_s: float | None = None) -> dict:
        """GET a read-only route. Raises BridgeError (non-200) or BridgeUnreachable."""
        status, raw = self._send("GET", path, params, timeout_s)
        return self._read_result("GET", path, status, raw)

    def post(self, path: str, params=None, *, timeout_s: float | None = None, mutation: bool = True) -> dict:
        """POST a route with all parameters in the query string.

        ``mutation=True`` (default) means the request can change game state: connection loss,
        read timeout, 5xx or an unparseable 200 raise BridgeUncertain. ``mutation=False`` is for
        future non-mutating POST routes and behaves like :meth:`get`.
        """
        status, raw = self._send("POST", path, params, timeout_s)
        if mutation:
            return self._write_result("POST", path, status, raw)
        return self._read_result("POST", path, status, raw)

    def ping(self, *, timeout_s: float | None = None) -> dict:
        """GET /ping (no token needed; answered even while the game is loading)."""
        return self.get("/ping", timeout_s=self.poll_timeout(timeout_s))


def client_from_env(bridge_url: str | None = None, timeout_s: float = DEFAULT_TIMEOUT_S) -> BridgeClient:
    """Build a client from ``bridge_url`` > ``CS2_BRIDGE_URL`` > default; token from env."""
    raw = bridge_url or os.environ.get(BRIDGE_URL_ENV) or DEFAULT_BRIDGE_URL
    return BridgeClient(normalize_bridge_url(raw), timeout_s=timeout_s)


__all__ = [
    "DEFAULT_BRIDGE_URL",
    "BRIDGE_URL_ENV",
    "TOKEN_ENV",
    "TOKEN_HEADER",
    "DEFAULT_TIMEOUT_S",
    "CONNECT_RETRY_DELAY_S",
    "POLL_TIMEOUT_S",
    "BridgeError",
    "BridgeUnreachable",
    "BridgeUncertain",
    "BridgeClient",
    "normalize_bridge_url",
    "encode_params",
    "client_from_env",
    "is_busy",
    "is_selection_busy",
    "is_tool_busy",
    "is_validation_rejected",
    "is_no_city",
    "is_locked",
    "is_insufficient_funds",
    "is_insufficient_permits",
]
