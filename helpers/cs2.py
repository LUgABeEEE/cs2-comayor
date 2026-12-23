"""Thin public client module: ``helpers/cs2.py``.

Importable either as ``helpers.cs2`` (``from helpers import cs2`` or ``import helpers.cs2``)
or directly from the ``helpers`` directory (``import cs2``). The canonical implementation
is :mod:`cs2_helpers.bridge`; this module only re-exports it for callers that prefer a
single flat ``cs2`` module::

    import cs2
    client = cs2.BridgeClient("http://127.0.0.1:8642")   # token: env CS2MCP_TOKEN
    ping = client.ping()                                  # GET /ping
    overview = client.get("/city/overview")               # read-only GET
    try:
        client.post("/build/road/connect", {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 0, "z2": 100})
    except cs2.BridgeUncertain as exc:
        ...  # the write may have taken effect: verify with reads, never auto-retry

Rules baked into the client: loopback http only, GET for reads, POST with query-string
parameters for state changes, no Origin/Referer headers, optional ``X-CS2MCP-Token`` from
``CS2MCP_TOKEN`` (never logged), 30 s default socket timeout, one connect retry (1 s) only
when the connection could not be established, and ``BridgeUncertain`` for any write whose
outcome is unknown. It never edits saves, memory or processes and it never probes with
state-changing requests.
"""

try:  # imported as ``helpers.cs2``
    from .cs2_helpers.bridge import (  # noqa: F401
        BRIDGE_URL_ENV,
        CONNECT_RETRY_DELAY_S,
        DEFAULT_BRIDGE_URL,
        DEFAULT_TIMEOUT_S,
        POLL_TIMEOUT_S,
        TOKEN_ENV,
        TOKEN_HEADER,
        BridgeClient,
        BridgeError,
        BridgeUncertain,
        BridgeUnreachable,
        client_from_env,
        encode_params,
        is_busy,
        is_insufficient_funds,
        is_insufficient_permits,
        is_locked,
        is_no_city,
        is_selection_busy,
        is_tool_busy,
        is_validation_rejected,
        normalize_bridge_url,
    )
except ImportError:  # executed directly from the helpers directory / as a script
    from cs2_helpers.bridge import (  # type: ignore[no-redef]  # noqa: F401
        BRIDGE_URL_ENV,
        CONNECT_RETRY_DELAY_S,
        DEFAULT_BRIDGE_URL,
        DEFAULT_TIMEOUT_S,
        POLL_TIMEOUT_S,
        TOKEN_ENV,
        TOKEN_HEADER,
        BridgeClient,
        BridgeError,
        BridgeUncertain,
        BridgeUnreachable,
        client_from_env,
        encode_params,
        is_busy,
        is_insufficient_funds,
        is_insufficient_permits,
        is_locked,
        is_no_city,
        is_selection_busy,
        is_tool_busy,
        is_validation_rejected,
        normalize_bridge_url,
    )

__version__ = "0.1.0"


def main(argv=None):
    """Tiny read-only CLI: ``python helpers/cs2.py [ping|state] [--bridge-url URL] [--json]``.

    Only GET /ping and GET /state are ever issued, so this is safe to run at any time.
    Exit codes: 0 ok, 2 usage, 3 bridge unreachable / error response.
    """
    import argparse
    import json
    import os
    import sys

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        from .cs2_helpers import bridge as _bridge
    except ImportError:
        import cs2_helpers.bridge as _bridge  # type: ignore[no-redef]
    parser = argparse.ArgumentParser(
        prog="cs2",
        description="Read-only CS2MCP bridge client: GET /ping or GET /state (never sends a write request).",
    )
    parser.add_argument("command", nargs="?", choices=["ping", "state"], default="ping", help="which read-only endpoint to call (default: ping)")
    parser.add_argument("--bridge-url", default=None, metavar="URL", help=f"default: ${_bridge.BRIDGE_URL_ENV} or {_bridge.DEFAULT_BRIDGE_URL}")
    parser.add_argument("--timeout-s", type=float, default=_bridge.DEFAULT_TIMEOUT_S, metavar="S", help=f"socket timeout (default {_bridge.DEFAULT_TIMEOUT_S:g})")
    parser.add_argument("--json", action="store_true", help="print the raw JSON response (default: same, indented)")
    args = parser.parse_args(argv)
    raw = args.bridge_url or os.environ.get(_bridge.BRIDGE_URL_ENV) or _bridge.DEFAULT_BRIDGE_URL
    try:
        if not (args.timeout_s > 0):
            raise ValueError("--timeout-s must be > 0")
        client = _bridge.BridgeClient(_bridge.normalize_bridge_url(raw), timeout_s=args.timeout_s)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        body = client.ping() if args.command == "ping" else client.get("/state", timeout_s=client.poll_timeout())
    except (_bridge.BridgeError, _bridge.BridgeUnreachable) as exc:
        print(f"cs2: {exc}", file=sys.stderr)
        return 3
    sys.stdout.write(json.dumps(body, ensure_ascii=False, indent=None if args.json else 2) + "\n")
    return 0


if __name__ == "__main__":
    import sys as _sys

    _sys.exit(main())


__all__ = [
    "BRIDGE_URL_ENV",
    "CONNECT_RETRY_DELAY_S",
    "DEFAULT_BRIDGE_URL",
    "DEFAULT_TIMEOUT_S",
    "POLL_TIMEOUT_S",
    "TOKEN_ENV",
    "TOKEN_HEADER",
    "BridgeClient",
    "BridgeError",
    "BridgeUncertain",
    "BridgeUnreachable",
    "client_from_env",
    "encode_params",
    "is_busy",
    "is_insufficient_funds",
    "is_insufficient_permits",
    "is_locked",
    "is_no_city",
    "is_selection_busy",
    "is_tool_busy",
    "is_validation_rejected",
    "normalize_bridge_url",
]
