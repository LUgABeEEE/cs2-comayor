"""Scriptable local fake of the CS2MCP HTTP bridge for offline tests.

Usage::

    from fake_bridge import FakeBridge, DROP

    bridge = FakeBridge()
    bridge.route("POST", "/build/road/connect",
                 (409, {"error": "another road operation is in progress, retry shortly"}),
                 {"built": True, "prefab": "Medium Road", "segments": []})
    bridge.start()
    try:
        ...  # point the helper at bridge.url
    finally:
        bridge.stop()

* Each route holds a script list. Every call consumes the next response; the last one is
  repeated ("sticky") once the script is exhausted.
* A response spec is one of: ``dict`` (HTTP 200 JSON), ``(status, dict|str|bytes)``,
  a callable ``fn(ctx) -> spec`` evaluated per call, or the ``DROP`` sentinel (close the
  connection without answering, to simulate a write with unknown outcome).
* ``GET /__requests`` returns every recorded request as JSON; ``bridge.requests`` is the
  same list in-process. Nothing here ever talks to a real bridge or game.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

DROP = object()


class Ctx:
    """Per-call handler context passed to callable response specs."""

    def __init__(self, bridge, method, path, params, raw_query, headers, body, call_index, seq):
        self.bridge = bridge
        self.method = method
        self.path = path
        self.params = params  # dict of decoded query parameters (last value wins)
        self.raw_query = raw_query
        self.headers = headers  # lower-case header names
        self.body = body
        self.call_index = call_index  # 1-based call count for this (method, path)
        self.seq = seq


class RequestRecord(dict):
    """Recorded request; dict-like so tests can assert on plain values."""

    @property
    def method(self):
        return self["method"]

    @property
    def path(self):
        return self["path"]


def _default_route(method, path, params):
    if path == "/ping" and method == "GET":
        return {"ok": True, "mod": "CS2MCP", "version": "0.9.0", "gameMode": "Game", "isLoading": False}
    if path == "/state" and method == "GET":
        return {
            "gameMode": "Game",
            "isLoading": False,
            "cityLoaded": True,
            "cityName": "Testville",
            "simulation": {
                "paused": True,
                "selectedSpeed": 0.0,
                "effectiveSpeed": 0.0,
                "frameIndex": 1000,
                "gameDateTime": "2026-01-01 00:00",
                "forcedPause": None,
            },
        }
    if path == "/build/tools/status" and method == "GET":
        return {
            "activeTool": "DefaultToolSystem",
            "tools": [
                {"tool": "BridgeToolSystem", "stage": "Idle", "active": False, "stuckSeconds": 0.0},
                {"tool": "BridgeRoadToolSystem", "stage": "Idle", "active": False, "stuckSeconds": 0.0},
                {"tool": "BridgeAreaToolSystem", "stage": "Idle", "active": False, "stuckSeconds": 0.0},
            ],
            "watchdogReactivations": 0,
            "lastReactivated": None,
        }
    if path == "/city/overview" and method == "GET":
        return {
            "cityName": "Testville",
            "population": 11321,
            "populationWithMoveIn": 11350,
            "averageHappiness": 76.5,
            "averageHealth": 82.0,
            "money": 1454009,
            "xp": 1234,
            "gameYear": 2029,
            "gameDateTime": "2029-05-01 12:00",
            "simulationPaused": True,
            "simulationSpeed": 0.0,
        }
    if path == "/city/labor" and method == "GET":
        return {"employed": 1973, "unemploymentRate": 9.5, "homelessCitizens": 0, "homelessnessRate": 0.0}
    if path == "/city/demand" and method == "GET":
        return {
            "residential": {"buildingDemand": {"lowDensity": 100, "mediumDensity": 40, "highDensity": 0}},
            "commercial": {"buildingDemand": 55},
            "industrial": {"buildingDemand": 12},
            "office": {"buildingDemand": 7},
        }
    if path == "/city/services" and method == "GET":
        return {
            "electricity": {"production": 425117, "consumption": 171920, "fulfilledConsumption": 168443, "batteryCharge": 0},
            "water": {"freshCapacity": 107000, "freshConsumption": 63868, "sewageCapacity": 100000, "sewageConsumption": 63868},
            "garbage": {"accumulationRate": 237792},
        }
    if path == "/city/budget" and method == "GET":
        return {"totalIncome": 1454009, "totalExpenses": -1197437, "totalTaxIncome": 1162117, "balance": 256572, "moneyDelta": 10690}
    if path == "/city/notifications" and method == "GET":
        return {
            "total": 3,
            "returned": 3,
            "countsByType": {"WaterNotEnough": 2, "RoadDeadEnd": 1},
            "notifications": [],
        }
    if path == "/game/saves" and method == "GET":
        return {"count": 0, "saves": []}
    if path == "/ui/popups" and method == "GET":
        return {"blockingPopupsEnabled": True, "autoDismissDuringRuns": False, "pendingMilestonePopup": None, "pendingSignaturePopups": [], "forcedPause": None}
    return (404, {"error": f"unknown endpoint: {path} (fake bridge has no default for {method} {path})"})


class FakeBridge:
    """Threaded local HTTP server that imitates the bridge's wire behaviour."""

    def __init__(self, routes=None, *, host="127.0.0.1", port=0):
        self._routes = {}
        self._used = {}
        self._defaults = {}
        self._lock = threading.Lock()
        self._requests = []
        self._seq = 0
        self._host = host
        self._port = port
        self._httpd = None
        self._thread = None
        if routes:
            for (method, path), spec in routes.items():
                if isinstance(spec, list):
                    self.route(method, path, *spec)
                else:
                    self.route(method, path, spec)

    # -- lifecycle ------------------------------------------------------------------------

    def start(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args):  # silence test output
                pass

            def _any(self):
                bridge._handle(self)

            do_GET = _any
            do_POST = _any
            do_PUT = _any
            do_DELETE = _any

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._httpd = Server((self._host, self._port), Handler)
        self._port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
            except Exception:
                pass
            try:
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        if self._thread is not None:
            try:
                self._thread.join(timeout=3)
            except Exception:
                pass
            self._thread = None

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, tb):
        self.stop()
        return False

    @property
    def url(self):
        return f"http://{self._host}:{self._port}"

    # -- scripting ------------------------------------------------------------------------

    def route(self, method, path, *responses):
        """Replace the script for (method, path). A bare response is repeated forever."""
        if not responses:
            raise ValueError("route() needs at least one response spec")
        with self._lock:
            self._routes[(method.upper(), path)] = list(responses)
            self._used[(method.upper(), path)] = 0
        return self

    def set(self, method, path, *responses):
        return self.route(method, path, *responses)

    def add_default(self, method, path, *responses):
        with self._lock:
            self._defaults[(method.upper(), path)] = list(responses)
            self._used[("__default__", method.upper(), path)] = 0
        return self

    # -- recorded requests ----------------------------------------------------------------

    @property
    def requests(self):
        with self._lock:
            return [RequestRecord(r) for r in self._requests]

    def clear_requests(self):
        with self._lock:
            self._requests = []

    def requests_for(self, path, method=None):
        out = []
        for r in self.requests:
            if r["path"] != path:
                continue
            if method is not None and r["method"] != method.upper():
                continue
            out.append(r)
        return out

    def calls(self, method, path):
        return len(self.requests_for(path, method))

    def posts(self):
        return [r for r in self.requests if r["method"] == "POST"]

    def snapshot(self):
        return self.requests

    # -- internals ------------------------------------------------------------------------

    def _record(self, method, path, params, raw_query, headers, body, raw_target):
        with self._lock:
            self._seq += 1
            rec = {
                "seq": self._seq,
                "method": method,
                "path": path,
                "params": params,
                "raw_query": raw_query,
                "raw_target": raw_target,
                "headers": headers,
                "body": body.decode("utf-8", "replace"),
                "body_len": len(body),
                "ts": time.time(),
            }
            self._requests.append(rec)
            return rec

    def _next_spec(self, method, path, params, raw_query, headers, body, seq):
        with self._lock:
            key = (method, path)
            if key in self._routes:
                scripts = self._routes[key]
                idx = self._used.get(key, 0)
                self._used[key] = idx + 1
                call_index = idx + 1
                script = scripts[min(idx, len(scripts) - 1)]
            elif key in self._defaults:
                scripts = self._defaults[key]
                dkey = ("__default__", method, path)
                idx = self._used.get(dkey, 0)
                self._used[dkey] = idx + 1
                call_index = idx + 1
                script = scripts[min(idx, len(scripts) - 1)]
            else:
                return None, 0
        ctx = Ctx(self, method, path, params, raw_query, headers, body, call_index, seq)
        if callable(script):
            script = script(ctx)
            if callable(script):  # allow factories returning handlers
                script = script(ctx)
        return script, call_index

    def _handle(self, handler):
        raw_target = handler.path
        parts = urlsplit(raw_target)
        path = parts.path
        params = {}
        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            params[key] = value
        headers = {k.lower(): v for k, v in handler.headers.items()}
        try:
            length = int(headers.get("content-length") or 0)
        except ValueError:
            length = 0
        body = handler.rfile.read(length) if length > 0 else b""
        if path == "/__requests" and handler.command == "GET":
            data = json.dumps(self.requests).encode("utf-8")
            handler.send_response_only(200)
            handler.send_header("Content-Type", "application/json; charset=utf-8")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        rec = self._record(handler.command, path, params, parts.query, headers, body, raw_target)
        try:
            spec, _ = self._next_spec(handler.command, path, params, parts.query, headers, body, rec["seq"])
            if spec is None:
                spec = _default_route(handler.command, path, params)
        except Exception as exc:  # a broken test handler becomes a visible 500
            spec = (500, {"error": f"fake bridge handler raised {type(exc).__name__}: {exc}"})
        if spec is DROP:
            handler.close_connection = True
            try:
                handler.connection.close()
            except Exception:
                pass
            return
        status = 200
        payload = spec
        if isinstance(spec, tuple) and len(spec) == 2 and isinstance(spec[0], int):
            status, payload = spec
        if isinstance(payload, (bytes, bytearray)):
            data = bytes(payload)
            ctype = "application/octet-stream"
        elif isinstance(payload, str):
            data = payload.encode("utf-8")
            ctype = "text/plain; charset=utf-8"
        else:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        handler.send_response_only(status)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        if data:
            try:
                handler.wfile.write(data)
                handler.wfile.flush()
            except OSError:
                pass


__all__ = ["FakeBridge", "DROP", "Ctx", "RequestRecord"]
