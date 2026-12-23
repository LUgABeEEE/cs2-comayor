"""Offline tests for the CS2 helper core (bridge client, runsteps, simstep).

Everything runs against :class:`fake_bridge.FakeBridge` on 127.0.0.1 with an ephemeral
port; no real bridge or game is contacted. Run from the repository with::

    python -m unittest discover -s helpers\\tests -v
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HELPERS = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(HELPERS) not in sys.path:
    sys.path.insert(0, str(HELPERS))

from fake_bridge import DROP, FakeBridge  # noqa: E402

from cs2_helpers import bridge as bridge_mod  # noqa: E402
from cs2_helpers import runsteps as rs  # noqa: E402
from cs2_helpers.bridge import (  # noqa: E402
    BridgeClient,
    BridgeError,
    BridgeUncertain,
    BridgeUnreachable,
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
from cs2_helpers.simstep import build_parser as sim_parser  # noqa: E402
from cs2_helpers.store import pid_alive, sha256_bytes  # noqa: E402

# --------------------------------------------------------------------------- fixtures

BUSY = "another road operation is in progress, retry shortly"
BUSY_BUILD = "another build operation is in progress, retry shortly"
VALIDATION_ROAD = "building the connection blocked by game validation (overlap, unsupported road type); nothing was changed"
VALIDATION_OP = "operation blocked by game validation (overlap, water, steep terrain, protected entity...); try a different position or target"
LOCKED_ROAD = "prefab 'Future Road' is locked (milestone not reached); pass force=true to build anyway"
NO_CITY = "no city loaded (in main menu or editor); load a save first"
STUCK_503 = "simulation thread did not respond within 10s (game still loading, or bridge system disabled)"

ROAD_OK_CONNECT = {"built": True, "prefab": "Medium Road", "segments": [{"road": {"index": 1, "version": 1}}], "start": {"x": 0, "z": 0}, "end": {"x": 0, "z": 100}, "note": "ok"}
ROAD_OK_BUILD = {"placed": True, "prefab": "Medium Road", "start": {"x": 0, "z": 0}, "end": {"x": 100, "z": 0}, "note": "ok"}
ZONE_OK = {"zoned": True, "zone": "EU Residential Medium", "dezone": False, "corners": [], "note": "ok"}
PLACE_OK = {"placed": True, "prefab": "Small Clinic", "position": {"x": 1, "y": 2, "z": 3}, "note": "ok"}
DEMOLISH_OK = {"demolished": True, "prefab": "Small Clinic", "entity": {"index": 5, "version": 2}, "note": "ok"}
TOGGLE_OK = {"index": 7, "version": 3, "inactive": True, "enabled": False, "optionMask": 8, "note": "ok"}
OVERVIEW_RICH = {"money": 250000}


def state_body(paused=False, frame=1000, forced=None, *, city=True, mode="Game"):
    return {
        "gameMode": mode,
        "isLoading": False,
        "cityLoaded": city,
        "cityName": "Testville" if city else None,
        "simulation": None
        if not city
        else {
            "paused": paused,
            "selectedSpeed": 0.0 if paused else 4.0,
            "effectiveSpeed": 0.0 if paused else 4.0,
            "frameIndex": frame,
            "gameDateTime": "2026-01-01 00:00",
            "forcedPause": forced,
        },
    }


def tools_body(busy_stage=None, active="DefaultToolSystem"):
    stage = busy_stage or "Idle"
    return {
        "activeTool": active if busy_stage else "DefaultToolSystem",
        "tools": [
            {"tool": "BridgeToolSystem", "stage": stage, "active": bool(busy_stage), "stuckSeconds": 0.0 if busy_stage is None else 12.5},
            {"tool": "BridgeRoadToolSystem", "stage": "Idle", "active": False, "stuckSeconds": 0.0},
        ],
        "watchdogReactivations": 0,
        "lastReactivated": None,
    }


def clean_env(extra=None):
    env = os.environ.copy()
    for key in ("CS2MCP_TOKEN", "CS2_BRIDGE_URL", "CS2_HELPER_WORKDIR"):
        env.pop(key, None)
    env["PYTHONPATH"] = str(HELPERS) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        for key, value in extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = str(value)
    return env


def wait_for(predicate, timeout=8.0, interval=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if predicate():
                return True
        except Exception:
            pass
        time.sleep(interval)
    try:
        return bool(predicate())
    except Exception:
        return False


def place_step(prefab="Small Clinic", x=10, z=20, **extra):
    step = {"action": "place.building", "params": {"prefab": prefab, "x": x, "z": z}}
    step.update(extra)
    return step


def road_step(x1=0, z1=0, x2=0, z2=100, **extra):
    params = {"prefab": "Medium Road", "x1": x1, "z1": z1, "x2": x2, "z2": z2}
    params.update(extra.pop("params", {}))
    step = {"action": "road.connect", "params": params}
    step.update(extra)
    return step


# --------------------------------------------------------------------------- base


class BridgeCase(unittest.TestCase):
    def setUp(self):
        self.bridge = FakeBridge().start()
        self._tmp = tempfile.TemporaryDirectory(prefix="cs2h_test_")
        self.tmpdir = Path(self._tmp.name)
        self.workdir = self.tmpdir / "wd"
        self._queue_count = 0

    def tearDown(self):
        self.bridge.stop()
        self._tmp.cleanup()

    # -- files ---------------------------------------------------------------------------

    def write_queue(self, steps, name=None):
        self._queue_count += 1
        path = self.tmpdir / (name or f"queue-{self._queue_count}.json")
        path.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")
        return path

    def write_raw_queue(self, text, name=None):
        self._queue_count += 1
        path = self.tmpdir / (name or f"queue-{self._queue_count}.json")
        path.write_text(text, encoding="utf-8")
        return path

    def read_status(self, workdir=None):
        return json.loads(((workdir or self.workdir) / "status.json").read_text(encoding="utf-8"))

    def read_events(self, workdir=None):
        path = (workdir or self.workdir) / "events.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def event_names(self, workdir=None):
        return [e["event"] for e in self.read_events(workdir)]

    def read_pos(self, workdir=None):
        path = (workdir or self.workdir) / "queue.pos"
        return int(path.read_text(encoding="utf-8").strip()) if path.exists() else None

    # -- processes -----------------------------------------------------------------------

    def run_tool(self, module, args, *, script=None, env_extra=None, timeout=60, bridge_url=True, cwd=None):
        env = clean_env(env_extra)
        if script:
            cmd = [sys.executable, str(HELPERS / script)]
        else:
            cmd = [sys.executable, "-m", module]
        args = [str(a) for a in args]
        if bridge_url:
            args = ["--bridge-url", self.bridge.url] + args
        return subprocess.run(
            cmd + args,
            cwd=str(cwd or HELPERS),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    def popen_tool(self, module, args, *, env_extra=None):
        env = clean_env(env_extra)
        cmd = [sys.executable, "-m", module] + [str(a) for a in args]
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
        return subprocess.Popen(
            cmd,
            cwd=str(HELPERS),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )

    def run_steps(self, steps=None, *extra, queue=None, workdir=None, env_extra=None, timeout=60, no_fsync=True, script=None, prog_module="cs2_helpers.runsteps"):
        q = queue if queue is not None else self.write_queue(steps)
        args = ["--workdir", str(workdir or self.workdir), "--queue", str(q)]
        if no_fsync:
            args.append("--no-fsync")
        if prog_module == "cs2_helpers.runsteps":
            args.append("--json")
        args += [str(a) for a in extra]
        cp = self.run_tool(prog_module, args, env_extra=env_extra, timeout=timeout, script=script)
        status = None
        if cp.stdout.strip():
            try:
                status = json.loads(cp.stdout)
            except json.JSONDecodeError:
                status = None
        return cp, status

    def run_sim(self, *extra, workdir=None, env_extra=None, timeout=60, script=None, json_out=True, prog="cs2_helpers.simstep"):
        args = ["--workdir", str(workdir or self.workdir)]
        if prog == "cs2_helpers.simstep":
            args.append("--no-fsync")
        if json_out:
            args.append("--json")
        args += [str(a) for a in extra]
        cp = self.run_tool(prog, args, env_extra=env_extra, timeout=timeout, script=script)
        status = None
        if cp.stdout.strip():
            try:
                status = json.loads(cp.stdout)
            except json.JSONDecodeError:
                status = None
        return cp, status

    def assertSchemaError(self, steps, *, label="queue"):
        self.bridge.clear_requests()
        cp, status = self.run_steps(steps, workdir=self.tmpdir / f"bad-{label}")
        self.assertEqual(cp.returncode, 2, f"{label}: expected exit 2, stdout={cp.stdout!r} stderr={cp.stderr!r}")
        self.assertEqual(self.bridge.requests, [], f"{label}: schema error must not send any request")
        self.assertFalse((self.tmpdir / f"bad-{label}" / "status.json").exists(), f"{label}: no status.json on schema error")
        self.assertNotIn("Traceback", cp.stderr, label)


# --------------------------------------------------------------------------- bridge client (in-process)


class BridgeClientTests(BridgeCase):
    def test_normalize_bridge_url(self):
        self.assertEqual(normalize_bridge_url("http://127.0.0.1:8642"), "http://127.0.0.1:8642")
        self.assertEqual(normalize_bridge_url("http://localhost:8642/"), "http://localhost:8642")
        self.assertEqual(normalize_bridge_url("  http://127.0.0.1:8642  "), "http://127.0.0.1:8642")
        for bad in [
            "https://127.0.0.1:8642",
            "http://192.168.1.50:8642",
            "http://127.0.0.1",
            "http://127.0.0.1:8642/api",
            "http://user:pw@127.0.0.1:8642",
            "http://127.0.0.1:99999",
            "ftp://127.0.0.1:8642",
            "",
            "127.0.0.1:8642",
        ]:
            with self.assertRaises(ValueError, msg=bad):
                normalize_bridge_url(bad)

    def test_encode_params(self):
        q = encode_params({"prefab": "Medium Road & Co", "n": 3, "x": 1.5, "flag": True, "off": False, "skip": None, "tiles": ["1:2", "3:4"]})
        self.assertEqual(q, "prefab=Medium+Road+%26+Co&n=3&x=1.5&flag=true&off=false&tiles=1%3A2%3B3%3A4")
        self.assertEqual(encode_params({}), "")
        self.assertEqual(encode_params({"a": None}), "")
        with self.assertRaises(ValueError):
            encode_params({"x": float("nan")})

    def test_ping_has_no_token_but_other_requests_do(self):
        self.bridge.route("GET", "/ping", {"ok": True, "mod": "CS2MCP", "version": "0.9.0", "gameMode": "Game", "isLoading": False})
        self.bridge.route("GET", "/state", state_body())
        client = BridgeClient(self.bridge.url, token="tok-secret-123")
        self.assertEqual(client.ping()["mod"], "CS2MCP")
        self.assertEqual(client.get("/state")["cityName"], "Testville")
        reqs = self.bridge.requests
        self.assertEqual([r["method"] for r in reqs], ["GET", "GET"])
        self.assertNotIn("x-cs2mcp-token", reqs[0]["headers"])
        self.assertEqual(reqs[1]["headers"].get("x-cs2mcp-token"), "tok-secret-123")
        for r in reqs:
            self.assertNotIn("origin", r["headers"])
            self.assertNotIn("referer", r["headers"])
            self.assertEqual(r["headers"].get("host"), self.bridge.url.replace("http://", ""))
        self.assertNotIn("tok-secret-123", repr(client))

    def test_token_read_from_env_only(self):
        self.bridge.route("GET", "/state", state_body())
        os.environ["CS2MCP_TOKEN"] = "env-token-xyz"
        try:
            client = BridgeClient(self.bridge.url)
        finally:
            os.environ.pop("CS2MCP_TOKEN", None)
        client.get("/state")
        self.assertEqual(self.bridge.requests[-1]["headers"].get("x-cs2mcp-token"), "env-token-xyz")
        plain = BridgeClient(self.bridge.url, token="")
        plain.get("/state")
        self.assertNotIn("x-cs2mcp-token", self.bridge.requests[-1]["headers"])

    def test_get_non_200_and_classification(self):
        self.bridge.route("GET", "/city/overview", (409, {"error": NO_CITY}))
        self.bridge.route("GET", "/city/demand", (500, {"error": "boom"}))
        self.bridge.route("GET", "/city/labor", (200, "not json at all"))
        client = BridgeClient(self.bridge.url, token="")
        with self.assertRaises(BridgeError) as cm:
            client.get("/city/overview")
        self.assertEqual(cm.exception.status, 409)
        self.assertIn("no city loaded", cm.exception.error)
        self.assertTrue(is_no_city(cm.exception))
        with self.assertRaises(BridgeError) as cm2:
            client.get("/city/demand")
        self.assertEqual(cm2.exception.status, 500)
        self.assertFalse(is_no_city(cm2.exception))
        with self.assertRaises(BridgeUnreachable):
            client.get("/city/labor")

    def test_post_error_classification(self):
        client = BridgeClient(self.bridge.url, token="")

        def post_raises(spec):
            self.bridge.route("POST", "/build/zone", spec)
            with self.assertRaises((BridgeError, BridgeUncertain)) as cm:
                client.post("/build/zone", {"zone": "X"})
            return cm.exception

        err = post_raises((409, {"error": BUSY_BUILD}))
        self.assertIsInstance(err, BridgeError)
        self.assertTrue(is_busy(err))
        self.assertTrue(is_tool_busy(err))
        self.assertFalse(is_validation_rejected(err))
        self.assertFalse(is_no_city(err))

        err = post_raises((409, {"error": VALIDATION_OP}))
        self.assertIsInstance(err, BridgeError)
        self.assertTrue(is_validation_rejected(err))
        self.assertFalse(is_busy(err))
        self.assertFalse(is_tool_busy(err))

        err = post_raises((409, {"error": VALIDATION_ROAD}))
        self.assertTrue(is_validation_rejected(err))

        err = post_raises((409, {"error": "zone 'X' is locked (milestone not reached); pass force=true to zone anyway"}))
        self.assertTrue(is_locked(err))
        self.assertFalse(is_busy(err))

        err = post_raises((409, {"error": "the game's own selection tool is open (Map Tiles or service district panel); close it and retry"}))
        self.assertTrue(is_selection_busy(err))
        self.assertTrue(is_tool_busy(err))
        self.assertFalse(is_busy(err))

        err = post_raises((409, {"error": "purchase refused by the game: not enough money (price 100, treasury 5)"}))
        self.assertTrue(is_insufficient_funds(err))
        self.assertFalse(is_tool_busy(err))

        err = post_raises((409, {"error": "purchase refused by the game: 4 tiles requested but only 1 permits left"}))
        self.assertTrue(is_insufficient_permits(err))

        err = post_raises((409, {"error": NO_CITY}))
        self.assertTrue(is_no_city(err))

        err = post_raises((503, {"error": STUCK_503}))
        self.assertIsInstance(err, BridgeUncertain)
        self.assertEqual(err.status, 503)

        err = post_raises((500, {"error": "internal"}))
        self.assertIsInstance(err, BridgeUncertain)

        err = post_raises((400, {"error": "rectangle too small"}))
        self.assertIsInstance(err, BridgeError)
        self.assertFalse(is_busy(err))
        self.assertFalse(is_validation_rejected(err))

        err = post_raises((409, "plain text, not the bridge error envelope"))
        self.assertIsInstance(err, BridgeUncertain)

        err = post_raises((200, "<html>not json</html>"))
        self.assertIsInstance(err, BridgeUncertain)

        err = post_raises(DROP)
        self.assertIsInstance(err, BridgeUncertain)
        self.assertEqual(self.bridge.calls("POST", "/build/zone"), 14)

    def test_get_drop_is_unreachable(self):
        self.bridge.route("GET", "/state", DROP)
        client = BridgeClient(self.bridge.url, token="")
        with self.assertRaises(BridgeUnreachable):
            client.get("/state")

    def test_connect_failure_retries_once_and_is_unreachable(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        client = BridgeClient(f"http://127.0.0.1:{port}", token="", timeout_s=0.5, connect_retry_delay_s=0.05)
        started = time.monotonic()
        with self.assertRaises(BridgeUnreachable):
            client.get("/ping")
        self.assertGreaterEqual(time.monotonic() - started, 0.04)
        with self.assertRaises(BridgeUnreachable):
            client.post("/build/zone", {"zone": "X"})

    def test_write_read_timeout_is_uncertain(self):
        def slow(ctx):
            time.sleep(0.5)
            return {"placed": True, "prefab": "Slow", "position": {"x": 0, "y": 0, "z": 0}}

        self.bridge.route("POST", "/build/place", slow)
        client = BridgeClient(self.bridge.url, token="", timeout_s=2.0)
        started = time.monotonic()
        with self.assertRaises(BridgeUncertain) as cm:
            client.post("/build/place", {"prefab": "Slow", "x": 0, "z": 0}, timeout_s=0.15)
        self.assertLess(time.monotonic() - started, 0.45)
        self.assertIsNone(cm.exception.status)
        # Token must not leak into exception text.
        client2 = BridgeClient(self.bridge.url, token="super-secret-token", timeout_s=2.0)
        self.bridge.route("POST", "/build/place", (503, {"error": f"bad things {STUCK_503} for super-secret-token"}))
        with self.assertRaises(BridgeUncertain) as cm2:
            client2.post("/build/place", {"prefab": "Slow", "x": 0, "z": 0})
        self.assertNotIn("super-secret-token", str(cm2.exception))


# --------------------------------------------------------------------------- schema / encoding


class RunstepsSchemaTests(BridgeCase):
    def test_schema_errors_exit_2_zero_requests(self):
        cases = {
            "unknown-action": [{"action": "teleport", "params": {}}],
            "missing-params": [{"action": "road.connect"}],
            "params-not-object": [{"action": "road.connect", "params": []}],
            "missing-required": [{"action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 0}}],
            "string-coordinate": [{"action": "road.connect", "params": {"prefab": "Medium Road", "x1": "0", "z1": 0, "x2": 0, "z2": 100}}],
            "null-coordinate": [{"action": "place.building", "params": {"prefab": "Small Clinic", "x": None, "z": 1}}],
            "bool-coordinate": [{"action": "place.building", "params": {"prefab": "Small Clinic", "x": True, "z": 1}}],
            "nan-coordinate": [{"action": "road.connect", "params": {"prefab": "Medium Road", "x1": float("nan"), "z1": 0, "x2": 0, "z2": 100}}],
            "inf-coordinate": [{"action": "place.building", "params": {"prefab": "Small Clinic", "x": float("inf"), "z": 1}}],
            "duplicate-id": [
                {"id": "dup", "action": "place.building", "params": {"prefab": "Small Clinic", "x": 1, "z": 1}},
                {"id": "dup", "action": "place.building", "params": {"prefab": "Small Clinic", "x": 2, "z": 2}},
            ],
            "zone-none-without-overwrite": [{"action": "zone.rect", "params": {"zone": "None", "x1": 0, "z1": 0, "x2": 100, "z2": 100}}],
            "zone-overwrite-not-bool": [{"action": "zone.rect", "params": {"zone": "EU Residential Medium", "x1": 0, "z1": 0, "x2": 100, "z2": 100, "overwrite": "true"}}],
            "zone-missing": [{"action": "zone.rect", "params": {"x1": 0, "z1": 0, "x2": 100, "z2": 100}}],
            "roadside-bad-side": [{"action": "place.roadside", "params": {"prefab": "Small Clinic", "road": "1:2", "side": "up"}}],
            "roadside-bad-road": [{"action": "place.roadside", "params": {"prefab": "Small Clinic", "road": "abc", "side": "left"}}],
            "roadside-bad-t": [{"action": "place.roadside", "params": {"prefab": "Small Clinic", "road": "1:2", "side": "left", "t": 1.5}}],
            "tile-buy-empty": [{"action": "tile.buy", "params": {"tiles": []}}],
            "tile-buy-too-many": [{"action": "tile.buy", "params": {"tiles": [f"{i}:1" for i in range(51)]}}],
            "tile-buy-bad-item": [{"action": "tile.buy", "params": {"tiles": ["100,200"]}}],
            "grid-missing-minor": [{"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "dz": 150}}],
            "grid-missing-axis": [{"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "minor": "Medium Road"}}],
            "grid-dx-too-small": [{"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 4, "dz": 150, "minor": "Medium Road"}}],
            "grid-dryrun-param": [{"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "dz": 150, "minor": "Medium Road", "dryRun": True}}],
            "grid-bad-water": [{"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "dz": 150, "minor": "Medium Road", "water": "swim"}}],
            "sim-hours-too-high": [{"action": "sim.run", "params": {"hours": 200}}],
            "sim-hours-too-low": [{"action": "sim.run", "params": {"hours": 0.01}}],
            "sim-bad-speed": [{"action": "sim.run", "params": {"hours": 1, "speed": 20}}],
            "sim-dismiss-not-bool": [{"action": "sim.run", "params": {"hours": 1, "dismissPopups": "yes"}}],
            "save-missing-name": [{"action": "save", "params": {}}],
            "demolish-negative-index": [{"action": "demolish", "params": {"index": -1, "version": 0}}],
            "unknown-step-field": [{"action": "save", "params": {"name": "a"}, "critcal": True}],
            "unknown-param": [{"action": "save", "params": {"name": "a", "force": True}}],
            "critical-not-bool": [{"action": "save", "params": {"name": "a"}, "critical": "yes"}],
            "split-not-bool": [{"action": "road.build", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 0, "z2": 100}, "split_on_fail": 1}],
            "cx-without-cz": [{"action": "road.build", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 0, "z2": 100, "cx": 5}}],
            "top-level-object": {"action": "save", "params": {"name": "a"}},
            "step-not-object": ["save"],
            "legacy-upstream-action": [{"action": "zone_rectangle", "params": {"zone": "X", "x1": 0, "z1": 0, "x2": 10, "z2": 10}}],
        }
        for label, steps in cases.items():
            self.assertSchemaError(steps, label=label)
        # Sanity: the validation helpers do not reject a valid queue.
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, status = self.run_steps([road_step()], workdir=self.tmpdir / "valid-sanity")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")

    def test_invalid_json_file_exit_2(self):
        bad = self.write_raw_queue("[{\"action\": \"save\", ")
        cp, _ = self.run_steps(queue=bad)
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(self.bridge.requests, [])
        self.assertIn("not valid UTF-8 JSON", cp.stderr)

    def test_missing_queue_file_exit_2(self):
        cp, _ = self.run_steps(queue=self.tmpdir / "nope.json")
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(self.bridge.requests, [])

    def test_missing_workdir_exit_2(self):
        q = self.write_queue([road_step()])
        cp = self.run_tool("cs2_helpers.runsteps", ["--queue", str(q), "--json"])
        self.assertEqual(cp.returncode, 2)
        self.assertIn("--workdir", cp.stderr)
        self.assertEqual(self.bridge.requests, [])

    def test_invalid_bridge_url_exit_2(self):
        q = self.write_queue([road_step()])
        cp = self.run_tool("cs2_helpers.runsteps", ["--bridge-url", "http://192.168.1.9:8642", "--workdir", str(self.workdir), "--queue", str(q)], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(self.bridge.requests, [])

    def test_bad_numeric_cli_args_exit_2(self):
        q = self.write_queue([road_step()])
        for extra in (["--reserve", "-5"], ["--from", "-1"], ["--from", "99"], ["--busy-timeout-s", "-1"], ["--http-timeout-s", "0"], ["--max-fails-per-tile", "-1"]):
            self.bridge.clear_requests()
            cp, _ = self.run_steps(queue=q, *extra)
            self.assertEqual(cp.returncode, 2, f"{extra}: {cp.stderr}")
            self.assertEqual(self.bridge.requests, [], f"{extra}")
            shutil.rmtree(self.workdir, ignore_errors=True)

    def test_zone_overwrite_default_false_and_explicit_true(self):
        self.bridge.route("POST", "/build/zone", ZONE_OK)
        steps = [
            {"id": "z-default", "action": "zone.rect", "params": {"zone": "EU Residential Medium", "x1": 0, "z1": 0, "x2": 120, "z2": 80}},
            {"id": "z-true", "action": "zone.rect", "params": {"zone": "EU Residential Medium", "x1": 120, "z1": 0, "x2": 240, "z2": 80, "overwrite": True}},
            {"id": "z-false", "action": "zone.rect", "params": {"zone": "EU Commercial Low", "x1": 240, "z1": 0, "x2": 360, "z2": 80, "overwrite": False}},
        ]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")
        posts = self.bridge.requests_for("/build/zone", "POST")
        self.assertEqual([p["params"]["overwrite"] for p in posts], ["false", "true", "false"])
        self.assertEqual(posts[0]["params"]["zone"], "EU Residential Medium")
        self.assertEqual(posts[0]["params"]["x2"], "120")
        for p in posts:
            self.assertEqual(p["method"], "POST")
            self.assertEqual(p["body_len"], 0)

    def test_special_characters_are_url_encoded(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        prefab = "Small Clinic & Co + Spa / Ünïcode"
        cp, status = self.run_steps([{"action": "place.building", "params": {"prefab": prefab, "x": 1.5, "z": -2.25, "rotation": 90, "y": 12, "force": True}}])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        req = self.bridge.requests_for("/build/place", "POST")[0]
        self.assertEqual(req["params"]["prefab"], prefab)
        self.assertEqual(req["params"]["x"], "1.5")
        self.assertEqual(req["params"]["z"], "-2.25")
        self.assertEqual(req["params"]["rotation"], "90")
        self.assertEqual(req["params"]["force"], "true")
        self.assertNotIn("Small Clinic & Co", req["raw_query"])
        self.assertIn("Small+Clinic+%26+Co+%2B+Spa+%2F+%C3%9Cn%C3%AFcode", req["raw_query"])  # space as '+', '&' and '+' percent-encoded


# --------------------------------------------------------------------------- happy path / encoding


class RunstepsHappyPathTests(BridgeCase):
    def build_full_queue(self):
        return [
            {"id": "road-connect", "action": "road.connect", "params": {"prefab": "Medium Road & Ave", "x1": 0, "z1": 0, "x2": 0, "z2": 100, "snap": 8, "e1": 1, "e2": 2, "cx": 5, "cz": 10, "force": False}, "note": "connect"},
            {"id": "road-build", "action": "road.build", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}},
            {"id": "zone", "action": "zone.rect", "params": {"zone": "EU Residential Medium", "x1": 10, "z1": 20, "x2": 130, "z2": 100}},
            {"id": "place", "action": "place.building", "params": {"prefab": "Small Clinic", "x": 10, "z": 20, "rotation": 90}},
            {"id": "roadside", "action": "place.roadside", "params": {"prefab": "Small Clinic", "road": "123:1", "side": "left", "t": 0.5, "gap": 2}},
            {"id": "shoreline", "action": "place.shoreline", "params": {"prefab": "Water Pumping Station", "x": 30, "z": 40}},
            {"id": "tiles", "action": "tile.buy", "params": {"tiles": ["1:1", "2:1", "1:1"]}},
            {"id": "demolish", "action": "demolish", "params": {"index": 5, "version": 2}},
            {"id": "toggle", "action": "toggle", "params": {"index": 7, "version": 3, "enabled": False}},
            {"id": "grid", "action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "dz": 150, "minor": "Medium Road", "medium": "Medium Road", "exclude": "5,5,20", "skipExisting": False, "water": "skip", "snap": 12, "gapMs": 200, "poll_s": 0.02, "timeout_s": 5}},
            {"id": "sim", "action": "sim.run", "params": {"hours": 1, "speed": 4, "poll_s": 0.02, "timeout_s": 5}},
            {"id": "save", "action": "save", "params": {"name": "grow-test-r1"}},
        ]

    def test_happy_path_all_actions_cursor_and_event_log(self):
        b = self.bridge
        b.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        b.route("POST", "/build/road", ROAD_OK_BUILD)
        b.route("POST", "/build/zone", ZONE_OK)
        b.route("POST", "/build/place", PLACE_OK)
        b.route("POST", "/build/place/roadside", PLACE_OK)
        b.route("POST", "/build/place/shoreline", PLACE_OK)
        b.route("POST", "/city/tiles/buy", {"purchased": 2, "tiles": [{"index": 1, "version": 1}, {"index": 2, "version": 1}], "cost": 40000, "moneyAfter": 1414009, "permitsRemaining": 3})
        b.route("GET", "/city/overview", lambda ctx: dict(
            cityName="Testville", population=11321, averageHappiness=76.5, averageHealth=82.0,
            money=1414009 if ctx.bridge.calls("POST", "/city/tiles/buy") > 0 else 1454009,
            gameYear=2029, simulationPaused=True, simulationSpeed=0.0,
        ))
        b.route("POST", "/build/demolish", DEMOLISH_OK)
        b.route("POST", "/build/toggle", TOGGLE_OK)
        b.route("POST", "/build/grid", {"jobId": 7, "state": "queued", "plan": {"pieces": 12, "toBuild": 10, "skipped": 2}})
        b.route("GET", "/build/grid/status", {"id": 7, "state": "queued", "counts": {}}, {"id": 7, "state": "running", "counts": {}}, {"id": 7, "state": "zoning", "counts": {}}, {"id": 7, "state": "done", "counts": {"total": 12, "ok": 10, "failed": 0, "skipped": 2}, "summary": "10 built, 2 skipped", "error": None})
        b.route("POST", "/sim/run", {"running": True, "inGameHours": 1, "speed": 4, "startFrame": 1000, "targetFrame": 11917, "dismissPopups": False, "dismissedNow": 0, "forcedPause": None, "note": ""})
        b.route("GET", "/state", state_body(True, 1000), state_body(False, 1100), state_body(True, 11917))
        b.route("POST", "/game/save", {"saving": True, "name": "grow-test-r1", "note": ""})
        b.route("GET", "/game/saves", {"count": 0, "saves": []}, {"count": 1, "saves": [{"id": "s1", "name": "grow-test-r1", "cityName": "Testville"}]})

        steps = self.build_full_queue()
        q = self.write_queue(steps, name="full-queue.json")
        cp, status = self.run_steps(None, "--save-confirm-wait-s", "0.02", "--save-confirm-timeout-s", "1", "--save-confirm-interval-s", "0.02", queue=q)
        self.assertEqual(cp.returncode, 0, f"stderr={cp.stderr}")
        self.assertIsNotNone(status)
        self.assertEqual(status["schema"], "cs2-helpers/status-v1")
        self.assertEqual(status["tool"], "runsteps")
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["cursor"]["next_index"], len(steps))
        self.assertIsNone(status["cursor"]["in_flight_index"])
        self.assertIsNone(status["blocked"])
        self.assertEqual(status["counts"], {"complete": 12, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0})
        self.assertEqual(self.read_pos(), len(steps))
        self.assertEqual(status["bridge"]["mod"], "CS2MCP")
        self.assertEqual(status["bridge"]["url"], self.bridge.url)
        self.assertEqual(status["queue"], {"file": str(q), "sha256": sha256_bytes(q.read_bytes()), "total": 12})
        self.assertEqual(self.read_status(), status)
        self.assertEqual(status["last_result"]["step_id"], "save")
        self.assertEqual(status["last_result"]["outcome"], "complete")
        self.assertEqual(status["last_result"]["detail"], "save_confirmed")
        # tile.buy details
        self.assertEqual(status["cash"]["money"], 1414009)
        self.assertIsNone(status["job"]["state"] if status["job"] is None else None)
        self.assertEqual(status["job"]["kind"], "save")
        self.assertEqual(status["job"]["state"], "confirmed")

        # ---- request audit: only GET reads + POST writes on expected paths
        reqs = self.bridge.requests
        allowed_reads = {"/ping", "/state", "/city/overview", "/build/tools/status", "/build/grid/status", "/game/saves"}
        allowed_writes = {"/build/road/connect", "/build/road", "/build/zone", "/build/place", "/build/place/roadside", "/build/place/shoreline", "/city/tiles/buy", "/build/demolish", "/build/toggle", "/build/grid", "/sim/run", "/game/save"}
        for r in reqs:
            if r["method"] == "GET":
                self.assertIn(r["path"], allowed_reads, r)
            else:
                self.assertEqual(r["method"], "POST", r)
                self.assertIn(r["path"], allowed_writes, r)
                self.assertEqual(r["body_len"], 0, r)
        self.assertEqual([r["path"] for r in reqs if r["method"] == "GET" and r["path"] == "/city/overview"], ["/city/overview"] * 12)
        # ---- per-action parameter checks
        rc = self.bridge.requests_for("/build/road/connect", "POST")[0]
        self.assertEqual(rc["params"], {"prefab": "Medium Road & Ave", "x1": "0", "z1": "0", "x2": "0", "z2": "100", "snap": "8", "e1": "1", "e2": "2", "cx": "5", "cz": "10", "force": "false"})
        rb = self.bridge.requests_for("/build/road", "POST")[0]
        self.assertNotIn("snap", rb["params"])
        self.assertEqual(rb["params"]["prefab"], "Medium Road")
        pb = self.bridge.requests_for("/build/place", "POST")[0]
        self.assertEqual((pb["params"]["x"], pb["params"]["z"], pb["params"]["rotation"]), ("10", "20", "90"))
        pr = self.bridge.requests_for("/build/place/roadside", "POST")[0]
        self.assertEqual((pr["params"]["road"], pr["params"]["side"], pr["params"]["t"], pr["params"]["gap"]), ("123:1", "left", "0.5", "2"))
        ps = self.bridge.requests_for("/build/place/shoreline", "POST")[0]
        self.assertNotIn("dryRun", ps["params"])
        tb = self.bridge.requests_for("/city/tiles/buy", "POST")[0]
        self.assertEqual(tb["params"]["tiles"], "1:1;2:1")
        self.assertEqual(tb["raw_query"].count("tiles="), 1)
        dm = self.bridge.requests_for("/build/demolish", "POST")[0]
        self.assertEqual((dm["params"]["index"], dm["params"]["version"]), ("5", "2"))
        tg = self.bridge.requests_for("/build/toggle", "POST")[0]
        self.assertEqual((tg["params"]["index"], tg["params"]["version"], tg["params"]["enabled"]), ("7", "3", "false"))
        gb = self.bridge.requests_for("/build/grid", "POST")[0]
        self.assertEqual(gb["params"]["minor"], "Medium Road")
        self.assertEqual((gb["params"]["dx"], gb["params"]["dz"]), ("150", "150"))
        self.assertEqual(gb["params"]["exclude"], "5,5,20")
        self.assertNotIn("dryRun", gb["params"])
        self.assertNotIn("poll_s", gb["params"])
        self.assertNotIn("timeout_s", gb["params"])
        self.assertEqual(self.bridge.calls("GET", "/build/grid/status"), 4)
        sb = self.bridge.requests_for("/sim/run", "POST")[0]
        self.assertEqual(sb["params"], {"hours": "1", "speed": "4"})  # step default speed 4 (omitted in the queue)
        self.assertNotIn("poll_s", sb["params"])
        sv = self.bridge.requests_for("/game/save", "POST")[0]
        self.assertEqual(sv["params"]["name"], "grow-test-r1")
        self.assertEqual(self.bridge.calls("GET", "/game/saves"), 2)

        # ---- events / human log
        events = self.read_events()
        names = [e["event"] for e in events]
        for required in ("run.start", "lock.acquired", "preflight", "step.start", "step.end", "run.end"):
            self.assertIn(required, names)
        self.assertEqual(names.count("step.start"), 12)
        self.assertEqual(names.count("step.end"), 12)
        for e in events:
            self.assertEqual(e["run_id"], status["run_id"])
            self.assertEqual(e["tool"], "runsteps")
            self.assertTrue(e["ts"])
        ends = [e for e in events if e["event"] == "step.end"]
        self.assertTrue(all(e["outcome"] == "complete" for e in ends))
        self.assertEqual([e["index"] for e in ends], list(range(12)))
        log_lines = (self.workdir / "run.log").read_text(encoding="utf-8").splitlines()
        self.assertTrue(log_lines)
        for line in log_lines:
            self.assertRegex(line, r"^\d\d:\d\d:\d\d ")
        leftovers = [p.name for p in self.workdir.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])
        self.assertFalse((self.workdir / ".lock").exists())
        self.assertEqual(cp.stdout.strip(), json.dumps(status, ensure_ascii=False, indent=2))  # stdout is exactly the status JSON

    def test_wrapper_scripts_runsteps_and_sim(self):
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, _ = self.run_steps([road_step()], script="runsteps.py", prog_module="wrapper")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        status = self.read_status()
        self.assertEqual(status["state"], "done")
        # --help works on both entry points, the client CLI and the module CLIs
        for script in ("runsteps.py", "sim.py", "cs2.py"):
            cp = self.run_tool(None, ["--help"], script=script, bridge_url=False)
            self.assertEqual(cp.returncode, 0, cp.stderr)
            self.assertIn("usage:", cp.stdout.lower())
        # cs2.py is a read-only probe: GET /ping only
        self.bridge.route("GET", "/ping", {"ok": True, "mod": "CS2MCP", "version": "0.9.0", "gameMode": "Game", "isLoading": False})
        self.bridge.clear_requests()
        cp = self.run_tool(None, ["ping", "--json"], script="cs2.py", bridge_url=True)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout)["mod"], "CS2MCP")
        self.assertEqual([(r["method"], r["path"]) for r in self.bridge.requests], [("GET", "/ping")])
        for module in ("cs2_helpers.runsteps", "cs2_helpers.simstep"):
            cp = self.run_tool(module, ["--help"], bridge_url=False)
            self.assertEqual(cp.returncode, 0, cp.stderr)
            self.assertIn("usage:", cp.stdout.lower())
        # human (non --json) summary of runsteps
        cp2, _ = self.run_steps([road_step()], workdir=self.tmpdir / "wd-human", prog_module="wrapper", script="runsteps.py")
        self.assertEqual(cp2.returncode, 0, cp2.stderr)
        self.assertIn("done", cp2.stdout)
        self.assertIn("counts: complete=1", cp2.stdout)


# --------------------------------------------------------------------------- resume


class RunstepsResumeTests(BridgeCase):
    def test_resume_from_preexisting_queue_pos_and_status(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        steps = [place_step(x=i + 1) for i in range(4)]
        q = self.write_queue(steps, name="four.json")
        sha = sha256_bytes(q.read_bytes())
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "queue.pos").write_text("2\n", encoding="utf-8")
        (self.workdir / "status.json").write_text(
            json.dumps(
                {
                    "schema": "cs2-helpers/status-v1",
                    "tool": "runsteps",
                    "state": "paused_for_reserve",
                    "queue": {"file": str(q), "sha256": sha, "total": 4},
                    "cursor": {"next_index": 2, "in_flight_index": None, "in_flight_step_id": None, "parent_split_of": None},
                    "blocked": None,
                    "counts": {"complete": 2, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0},
                }
            ),
            encoding="utf-8",
        )
        cp, status = self.run_steps(queue=q)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["cursor"]["next_index"], 4)
        self.assertEqual(status["counts"]["complete"], 2)
        self.assertEqual(self.read_pos(), 4)
        posts = self.bridge.requests_for("/build/place", "POST")
        self.assertEqual([p["params"]["x"] for p in posts], ["3", "4"])
        self.assertEqual(len(self.bridge.requests_for("/city/overview", "GET")), 2)
        names = self.event_names()
        self.assertEqual(names.count("step.start"), 2)
        self.assertNotIn("queue.changed", names)
        self.assertNotIn("resume.refused", names)

    def test_explicit_from_overrides_cursor(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        steps = [place_step(x=i + 1) for i in range(4)]
        q = self.write_queue(steps, name="four.json")
        sha = sha256_bytes(q.read_bytes())
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "queue.pos").write_text("2\n", encoding="utf-8")
        (self.workdir / "status.json").write_text(
            json.dumps({"tool": "runsteps", "state": "paused_for_reserve", "queue": {"sha256": sha}, "cursor": {"next_index": 2}, "blocked": None}),
            encoding="utf-8",
        )
        cp, status = self.run_steps(None, "--from", "3", queue=q)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["cursor"]["next_index"], 4)
        self.assertEqual(status["counts"]["complete"], 1)
        posts = self.bridge.requests_for("/build/place", "POST")
        self.assertEqual([p["params"]["x"] for p in posts], ["4"])
        self.assertEqual(self.read_pos(), 4)

    def test_status_and_queue_pos_mismatch_takes_smaller_and_warns(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        steps = [place_step(x=i + 1) for i in range(4)]
        q = self.write_queue(steps, name="four.json")
        sha = sha256_bytes(q.read_bytes())
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "queue.pos").write_text("1\n", encoding="utf-8")
        (self.workdir / "status.json").write_text(
            json.dumps({"tool": "runsteps", "state": "paused_for_reserve", "queue": {"sha256": sha}, "cursor": {"next_index": 3}, "blocked": None}),
            encoding="utf-8",
        )
        cp, status = self.run_steps(queue=q)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["counts"]["complete"], 3)
        posts = self.bridge.requests_for("/build/place", "POST")
        self.assertEqual([p["params"]["x"] for p in posts], ["2", "3", "4"])
        mismatch = [e for e in self.read_events() if e["event"] == "cursor.mismatch"]
        self.assertEqual(len(mismatch), 1)
        self.assertEqual(mismatch[0]["chosen"], 1)

    def test_queue_changed_requires_explicit_from(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        q1 = self.write_queue([place_step(x=1), place_step(x=2)], name="a.json")
        cp, status = self.run_steps(queue=q1)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.read_pos(), 2)
        self.bridge.clear_requests()
        q2 = self.write_queue([place_step(x=1), place_step(x=2), place_step(x=3)], name="b.json")
        cp, _ = self.run_steps(queue=q2)
        self.assertEqual(cp.returncode, 2, cp.stderr)
        self.assertIn("--from", cp.stderr)
        self.assertEqual(self.bridge.requests, [])
        self.assertEqual(self.read_pos(), 2)
        self.assertIn("queue.changed", self.event_names())
        old_status = self.read_status()
        self.assertEqual(old_status["state"], "done")  # refusal did not overwrite status.json
        # Explicit --from runs with warning event but succeeds.
        cp, status = self.run_steps(None, "--from", "0", queue=q2)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["counts"]["complete"], 3)
        self.assertEqual([p["params"]["x"] for p in self.bridge.requests_for("/build/place", "POST")], ["1", "2", "3"])
        events = self.read_events()
        changed = [e for e in events if e["event"] == "queue.changed"]
        self.assertTrue(any(e.get("explicit_from") is True for e in changed))
        # A third queue with --from 2 only runs index 2 and still records queue.changed.
        self.bridge.clear_requests()
        q3 = self.write_queue([place_step(x=7), place_step(x=8), place_step(x=9)], name="c.json")
        cp, status = self.run_steps(None, "--from", "2", queue=q3, workdir=self.tmpdir / "fresh-wd")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual([p["params"]["x"] for p in self.bridge.requests_for("/build/place", "POST")], ["9"])

    def test_rerun_finished_queue_is_noop_done(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        q = self.write_queue([place_step(x=1)])
        cp, _ = self.run_steps(queue=q)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.bridge.clear_requests()
        cp, status = self.run_steps(queue=q)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["counts"]["complete"], 0)
        self.assertEqual([r for r in self.bridge.requests if r["path"] != "/ping" and r["path"] != "/state"], [])
        self.assertEqual(self.bridge.posts(), [])

    def test_status_from_other_tool_is_ignored_for_cursor(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        steps = [place_step(x=1), place_step(x=2), place_step(x=3)]
        q = self.write_queue(steps, name="three.json")
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "queue.pos").write_text("2\n", encoding="utf-8")
        # simstep was the last writer of status.json: its cursor is meaningless for runsteps.
        (self.workdir / "status.json").write_text(json.dumps({"tool": "simstep", "state": "paused_for_reserve", "cursor": {"next_index": 0}, "blocked": None, "queue": None}), encoding="utf-8")
        cp, status = self.run_steps(queue=q)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual([p["params"]["x"] for p in self.bridge.requests_for("/build/place", "POST")], ["3"])
        self.assertEqual(status["cursor"]["next_index"], 3)


# --------------------------------------------------------------------------- busy


class RunstepsBusyTests(BridgeCase):
    def test_busy_wait_then_retry_same_step(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": BUSY}), ROAD_OK_CONNECT)
        self.bridge.route("GET", "/build/tools/status", tools_body("CreateDefinitions", active="BridgeToolSystem"), tools_body())
        cp, status = self.run_steps([road_step()], "--busy-timeout-s", "5", "--busy-poll-s", "0.02")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["counts"]["complete"], 1)
        self.assertIsNone(status["blocked"])
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)
        self.assertEqual(self.bridge.calls("GET", "/build/tools/status"), 2)
        names = self.event_names()
        self.assertIn("busy.wait", names)
        self.assertIn("waiting_busy", names)
        self.assertIn("step.retry_busy", names)
        self.assertEqual(names.count("step.start"), 1)
        self.assertEqual(names.count("step.end"), 1)
        busy = [e for e in self.read_events() if e["event"] == "busy.wait"][0]
        self.assertEqual(busy["state"], "waiting_busy")
        self.assertIn("operation is in progress", busy["detail"])
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual(posts[0]["params"], posts[1]["params"])  # exact same request re-sent
        # Both POSTs bracketed by overview reads; no overview read during the wait loop.
        self.assertEqual(self.bridge.calls("GET", "/city/overview"), 1)

    def test_busy_timeout_blocks_exit_4_cursor_kept_then_rerun_resumes(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": BUSY}))
        self.bridge.route("GET", "/build/tools/status", lambda ctx: tools_body("CreateDefinitions", active="BridgeToolSystem"))
        cp, status = self.run_steps([road_step(), road_step(x2=50)], "--busy-timeout-s", "0.15", "--busy-poll-s", "0.03")
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "tool_busy")
        self.assertIn("BridgeToolSystem", status["blocked"]["detail"])
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertIsNone(status["cursor"]["in_flight_index"])
        self.assertEqual(status["last_result"]["outcome"], "failed")
        self.assertEqual(status["last_result"]["detail"], "blocked_tool_busy")
        self.assertEqual(status["counts"]["failed"], 0)
        self.assertEqual(status["counts"]["complete"], 0)
        self.assertEqual(self.read_pos(), 0)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)
        self.assertGreaterEqual(self.bridge.calls("GET", "/build/tools/status"), 2)
        self.assertIn("blocked", self.event_names())
        # Bridge recovers; a plain rerun (no --from) continues from the same cursor.
        self.bridge.clear_requests()
        self.bridge.route("GET", "/build/tools/status", tools_body())
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, status = self.run_steps([road_step(), road_step(x2=50)], "--busy-timeout-s", "2", "--busy-poll-s", "0.02")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["counts"]["complete"], 2)
        self.assertEqual(status["cursor"]["next_index"], 2)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)

    def test_busy_timeout_zero_does_not_wait(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": BUSY}))
        cp, status = self.run_steps([road_step()], "--busy-timeout-s", "0")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["blocked"]["kind"], "tool_busy")
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)
        self.assertEqual(self.bridge.calls("GET", "/build/tools/status"), 0)
        self.assertEqual(self.read_pos(), 0)

    def test_selection_tool_busy_on_tile_buy_is_waited(self):
        selection_busy = (409, {"error": "the game's own selection tool is open (Map Tiles or service district panel); close it and retry"})
        self.bridge.route(
            "POST",
            "/city/tiles/buy",
            selection_busy,
            selection_busy,
            {"purchased": 1, "tiles": [{"index": 4, "version": 2}], "cost": 1000, "moneyAfter": 999000, "permitsRemaining": 0},
        )
        cp, status = self.run_steps([{"action": "tile.buy", "params": {"tiles": ["4:2"]}}], "--busy-timeout-s", "2", "--busy-poll-s", "0.02")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")
        # Tools report Idle during a selection-tool clash, so the second retry must back off
        # busy_poll_s instead of hammering the bridge; third attempt succeeds.
        self.assertEqual(self.bridge.calls("POST", "/city/tiles/buy"), 3)
        self.assertEqual(self.bridge.calls("GET", "/build/tools/status"), 2)
        self.assertEqual([e["event"] for e in self.read_events()].count("step.retry_busy"), 2)
        self.assertEqual(status["last_result"]["money_after"], 999000)
        self.assertEqual(status["last_result"]["detail"], "purchased:1")


# --------------------------------------------------------------------------- uncertain


class RunstepsUncertainTests(BridgeCase):
    def test_503_is_uncertain_never_replayed_until_explicit_from(self):
        self.bridge.route("POST", "/build/road/connect", (503, {"error": STUCK_503}), ROAD_OK_CONNECT)
        cp, status = self.run_steps([road_step()])
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(status["last_result"]["outcome"], "unverified")
        self.assertEqual(status["counts"]["unverified"], 1)
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertIsNone(status["cursor"]["in_flight_index"])
        self.assertEqual(self.read_pos(), 0)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)
        self.assertEqual(status["last_result"]["http_status"], 503)
        blocked_events = [e for e in self.read_events() if e["event"] == "blocked"]
        self.assertEqual(blocked_events[-1]["kind"], "outcome_uncertain")
        # Plain rerun: refused before ANY request is sent.
        self.bridge.clear_requests()
        cp, status2 = self.run_steps([road_step()])
        self.assertEqual(cp.returncode, 4)
        self.assertEqual(self.bridge.requests, [])
        self.assertEqual(status2["state"], "blocked")
        self.assertEqual(status2["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(self.read_status()["blocked"]["kind"], "outcome_uncertain")
        refused = [e for e in self.read_events() if e["event"] == "resume.refused"]
        self.assertTrue(refused)
        self.assertEqual(refused[0]["reason"], "outcome_uncertain")
        self.assertIn("--from", cp.stderr)
        # Explicit --from replays the step exactly once.
        cp, status3 = self.run_steps([road_step()], "--from", "0")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status3["state"], "done")
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)
        self.assertEqual(self.read_pos(), 1)

    def test_dropped_connection_on_write_is_uncertain(self):
        self.bridge.route("POST", "/build/zone", DROP)
        cp, status = self.run_steps([{"action": "zone.rect", "params": {"zone": "EU Residential Medium", "x1": 0, "z1": 0, "x2": 100, "z2": 100}}])
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(status["last_result"]["outcome"], "unverified")
        self.assertIsNone(status["last_result"]["http_status"])
        self.assertEqual(self.bridge.calls("POST", "/build/zone"), 1)
        self.assertEqual(status["counts"]["unverified"], 1)

    def test_tile_buy_503_uncertain(self):
        self.bridge.route("POST", "/city/tiles/buy", (503, {"error": STUCK_503}))
        cp, status = self.run_steps([{"action": "tile.buy", "params": {"tiles": ["8:1", "9:1"]}}])
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(status["last_result"]["action"], "tile.buy")
        self.assertEqual(status["last_result"]["outcome"], "unverified")
        self.assertEqual(self.bridge.calls("POST", "/city/tiles/buy"), 1)
        self.bridge.clear_requests()
        cp, _ = self.run_steps([{"action": "tile.buy", "params": {"tiles": ["8:1", "9:1"]}}])
        self.assertEqual(cp.returncode, 4)
        self.assertEqual(self.bridge.requests, [])

    def test_200_without_success_marker_is_uncertain(self):
        self.bridge.route("POST", "/build/place", {"ok": True})
        cp, status = self.run_steps([place_step()])
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(status["last_result"]["outcome"], "unverified")
        self.assertEqual(status["last_result"]["detail"], "unexpected_response")

    def test_500_on_write_is_uncertain_not_failed(self):
        self.bridge.route("POST", "/build/place", (500, {"error": "the game applied the change, but finishing failed"}))
        cp, status = self.run_steps([place_step()])
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(status["counts"], {"complete": 0, "exists": 0, "skipped": 0, "failed": 0, "unverified": 1})
        self.assertEqual(self.bridge.calls("POST", "/build/place"), 1)

    def test_crash_while_running_in_flight_refused(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        steps = [place_step(x=1), place_step(x=2)]
        q = self.write_queue(steps, name="two.json")
        sha = sha256_bytes(q.read_bytes())
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "queue.pos").write_text("0\n", encoding="utf-8")
        (self.workdir / "status.json").write_text(
            json.dumps({"tool": "runsteps", "state": "running", "queue": {"sha256": sha}, "cursor": {"next_index": 0, "in_flight_index": 0, "in_flight_step_id": "s0000"}, "blocked": None}),
            encoding="utf-8",
        )
        cp, _ = self.run_steps(queue=q)
        self.assertEqual(cp.returncode, 4)
        self.assertEqual(self.bridge.requests, [])
        refused = [e for e in self.read_events() if e["event"] == "resume.refused"]
        self.assertEqual(refused[-1]["reason"], "interrupted_in_flight")
        self.assertEqual(self.read_status()["state"], "running")
        # Human verified step 0 did apply: skip it with --from 1.
        cp, status = self.run_steps(None, "--from", "1", queue=q)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual([p["params"]["x"] for p in self.bridge.requests_for("/build/place", "POST")], ["2"])
        self.assertEqual(status["cursor"]["next_index"], 2)


# --------------------------------------------------------------------------- splitting


class RunstepsSplitTests(BridgeCase):
    def test_split_success_sends_three_subsegments(self):
        def connect(ctx):
            if ctx.call_index == 1:
                return (409, {"error": VALIDATION_ROAD})
            return ROAD_OK_CONNECT

        self.bridge.route("POST", "/build/road/connect", connect)
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320, params={"snap": 8})])
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["counts"], {"complete": 1, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0})
        self.assertEqual(status["cursor"]["next_index"], 1)
        last = status["last_result"]
        self.assertEqual(last["outcome"], "complete")
        self.assertEqual(last["detail"], "split:3")
        self.assertEqual([s["outcome"] for s in last["substeps"]], ["complete", "complete", "complete"])
        self.assertEqual([s["substep"] for s in last["substeps"]], [1, 2, 3])
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual(len(posts), 4)
        child = posts[1:]
        self.assertEqual([(p["params"]["x1"], p["params"]["z1"], p["params"]["x2"], p["params"]["z2"]) for p in child], [("0", "0", "0", "106.667"), ("0", "106.667", "0", "213.333"), ("0", "213.333", "0", "320")])
        for p in child:
            self.assertEqual(p["params"]["prefab"], "Medium Road")
            self.assertEqual(p["params"]["snap"], "8")
        for p, expected_len in zip(child, (106.667, 106.666, 106.667)):
            length = abs(float(p["params"]["z2"]) - float(p["params"]["z1"]))
            self.assertAlmostEqual(length, expected_len, places=2)
            self.assertLessEqual(length, 150.0)
        events = self.read_events()
        names = [e["event"] for e in events]
        self.assertIn("step.split", names)
        split_evt = [e for e in events if e["event"] == "step.split"][0]
        self.assertEqual(split_evt["parts"], 3)
        self.assertEqual([s["step_id"] for s in split_evt["substeps"]], ["s0000.s1", "s0000.s2", "s0000.s3"])
        child_ends = [e for e in events if e["event"] == "step.end" and e.get("step_id", "").startswith("s0000.s")]
        self.assertEqual(len(child_ends), 3)
        self.assertTrue(all(e["parent_id"] == "s0000" and e["outcome"] == "complete" for e in child_ends))
        self.assertEqual(names.count("step.start"), 4)

    def test_split_partial_failure_stops_at_rejected_segment(self):
        def connect(ctx):
            if ctx.call_index == 1:
                return (409, {"error": VALIDATION_ROAD})
            if ctx.call_index == 2:
                return ROAD_OK_CONNECT
            if ctx.call_index == 3:
                return (409, {"error": VALIDATION_ROAD})
            return ROAD_OK_CONNECT  # must never be reached

        self.bridge.route("POST", "/build/road/connect", connect)
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320)])
        self.assertEqual(cp.returncode, 6, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "failed")
        last = status["last_result"]
        self.assertEqual(last["outcome"], "split")
        self.assertEqual(last["detail"], "1/3")
        self.assertEqual([s["outcome"] for s in last["substeps"]], ["complete", "failed"])
        self.assertEqual(status["counts"], {"complete": 0, "exists": 0, "skipped": 0, "failed": 1, "unverified": 0})
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 3)
        self.assertEqual(self.read_pos(), 1)
        self.assertEqual(status["cursor"]["next_index"], 1)
        self.assertIn("step.split", self.event_names())

    def test_split_uncertain_midway_blocks_and_does_not_continue(self):
        def connect(ctx):
            if ctx.call_index == 1:
                return (409, {"error": VALIDATION_ROAD})
            if ctx.call_index == 2:
                return ROAD_OK_CONNECT
            if ctx.call_index == 3:
                return (503, {"error": STUCK_503})
            return ROAD_OK_CONNECT

        self.bridge.route("POST", "/build/road/connect", connect)
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320)])
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        last = status["last_result"]
        self.assertEqual(last["outcome"], "unverified")
        self.assertEqual(last["detail"], "split_substep_uncertain")
        self.assertEqual([s["outcome"] for s in last["substeps"]], ["complete", "unverified"])
        self.assertEqual(status["counts"]["unverified"], 1)
        self.assertEqual(status["counts"]["failed"], 0)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 3)  # third sub-segment never sent
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertEqual(self.read_pos(), 0)
        self.bridge.clear_requests()
        cp, _ = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320)])
        self.assertEqual(cp.returncode, 4)
        self.assertEqual(self.bridge.requests, [])
        # Explicit --from replays only from the uncertain sub-segment onwards: the parent
        # road and the already built sub-segment are NOT sent again.
        self.bridge.clear_requests()
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320)], "--from", "0")
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["last_result"]["outcome"], "complete")
        self.assertEqual(status["last_result"]["detail"], "split:3")
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual([(p["params"]["z1"], p["params"]["z2"]) for p in posts], [("106.667", "213.333"), ("213.333", "320")])
        self.assertNotIn("partial_split", status["tool_specific"])

    def test_split_keeps_prefab_snap_elevation_force_and_drops_curve_control(self):
        def connect(ctx):
            if ctx.call_index == 1:
                return (409, {"error": VALIDATION_ROAD})
            return ROAD_OK_CONNECT

        self.bridge.route("POST", "/build/road/connect", connect)
        params = {"snap": 12, "e1": 1.5, "e2": 2, "cx": 10, "cz": 5, "force": False}
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320, params=params)])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        for p in self.bridge.requests_for("/build/road/connect", "POST")[1:]:
            self.assertEqual(p["params"]["snap"], "12")
            self.assertEqual(p["params"]["e1"], "1.5")
            self.assertEqual(p["params"]["e2"], "2")
            self.assertEqual(p["params"]["force"], "false")
            self.assertNotIn("cx", p["params"])
            self.assertNotIn("cz", p["params"])

    def test_road_build_split_uses_build_endpoint_without_snap(self):
        self.bridge.route("POST", "/build/road", (409, {"error": VALIDATION_ROAD}), ROAD_OK_BUILD)
        step = {"action": "road.build", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 320, "z2": 0}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["last_result"]["detail"], "split:3")
        posts = self.bridge.requests_for("/build/road", "POST")
        self.assertEqual(len(posts), 4)
        child = posts[1:]
        self.assertEqual([(p["params"]["x1"], p["params"]["x2"]) for p in child], [("0", "106.667"), ("106.667", "213.333"), ("213.333", "320")])
        for p in child:
            self.assertEqual(p["params"]["z1"], "0")
            self.assertEqual(p["params"]["z2"], "0")
            self.assertNotIn("snap", p["params"])
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 0)

    def test_short_road_validation_fails_without_split(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": VALIDATION_ROAD}))
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=100)])
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["last_result"]["outcome"], "failed")
        self.assertEqual(status["last_result"]["detail"], "rejected")
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)
        self.assertNotIn("step.split", self.event_names())

    def test_road_exactly_150m_is_not_split(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": VALIDATION_ROAD}))
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=150)])
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)
        self.assertNotIn("step.split", self.event_names())

    def test_split_on_fail_false_disables_split(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": VALIDATION_ROAD}))
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320, split_on_fail=False)])
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(status["last_result"]["outcome"], "failed")
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)

    def test_zone_validation_never_splits(self):
        self.bridge.route("POST", "/build/zone", (409, {"error": VALIDATION_OP}))
        cp, status = self.run_steps([{"action": "zone.rect", "params": {"zone": "EU Residential Medium", "x1": 0, "z1": 0, "x2": 200, "z2": 150}}])
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(status["last_result"]["outcome"], "failed")
        self.assertEqual(status["last_result"]["detail"], "rejected")
        self.assertEqual(self.bridge.calls("POST", "/build/zone"), 1)
        self.assertNotIn("step.split", self.event_names())

    def test_locked_prefab_fails_without_retry(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": LOCKED_ROAD}))
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320)])
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(status["last_result"]["outcome"], "failed")
        self.assertEqual(status["last_result"]["detail"], "locked")
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)
        self.assertEqual(self.bridge.calls("GET", "/build/tools/status"), 0)
        self.assertNotIn("step.split", self.event_names())

    def test_400_unknown_prefab_fails_not_busy(self):
        self.bridge.route("POST", "/build/road/connect", (404, {"error": "unknown network prefab 'Nope Road'"}))
        cp, status = self.run_steps([road_step(z2=320, params={"prefab": "Nope Road"})])
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(status["last_result"]["http_status"], 404)
        self.assertEqual(status["last_result"]["detail"], "http_error")
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)

    def test_split_busy_on_subsegment_retries_same_subsegment(self):
        def connect(ctx):
            if ctx.call_index == 1:
                return (409, {"error": VALIDATION_ROAD})
            if ctx.call_index == 3:
                return (409, {"error": BUSY})
            return ROAD_OK_CONNECT

        self.bridge.route("POST", "/build/road/connect", connect)
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320)], "--busy-timeout-s", "2", "--busy-poll-s", "0.02")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["last_result"]["detail"], "split:3")
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual(len(posts), 5)  # parent + sub1 + busy sub2 + retried sub2 + sub3
        self.assertEqual(posts[2]["params"], posts[3]["params"])
        self.assertEqual(posts[2]["params"]["z1"], "106.667")
        self.assertIn("step.retry_busy", self.event_names())


# --------------------------------------------------------------------------- split precheck aborts / partial resume


class RunstepsSplitPrecheckTests(BridgeCase):
    """t7 / F-4: a cash precheck that cannot read /city/overview between split
    sub-segments must not escape as INTERNAL, and a later run must not replay the
    parent road or the sub-segments that were already built."""

    @staticmethod
    def _connect_script(ctx):
        if ctx.call_index == 1:
            return (409, {"error": VALIDATION_ROAD})
        return ROAD_OK_CONNECT

    def test_overview_read_failure_mid_split_is_blocked_read_failure_and_resume_skips_built(self):
        def overview(ctx):
            if ctx.call_index == 3:  # first sub-segment built; precheck before sub-segment 2
                return (500, {"error": "overview read failed: simulation thread busy"})
            return dict(OVERVIEW_RICH, money=900000)

        self.bridge.route("GET", "/city/overview", overview)
        self.bridge.route("POST", "/build/road/connect", self._connect_script)
        steps = [road_step(x1=0, z1=0, x2=0, z2=320, params={"snap": 8})]

        cp, status = self.run_steps(steps)
        # ---- clean documented stop: exit 4 BLOCKED, kind read_failure, NOT exit 1 / uncertain
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertNotIn("Traceback", cp.stderr)
        self.assertIsNotNone(status)
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "read_failure")
        self.assertIn("city/overview", status["blocked"]["detail"])
        self.assertIn("500", status["blocked"]["detail"])
        last = status["last_result"]
        self.assertEqual(last["index"], 0)
        self.assertEqual(last["step_id"], "s0000")
        self.assertEqual(last["outcome"], "pending")  # nothing was sent for sub-segment 2
        self.assertEqual(last["detail"], "split_cash_precheck_failed")
        self.assertIsNone(last["http_status"])
        self.assertIn("overview", last["error"])
        self.assertEqual(last["split_progress"], {"completed": 1, "total": 3})
        self.assertEqual([(s["substep"], s["step_id"], s["outcome"]) for s in last["substeps"]], [(1, "s0000.s1", "complete")])
        self.assertEqual(status["counts"], {"complete": 0, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0})
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertIsNone(status["cursor"]["in_flight_index"])
        self.assertEqual(self.read_pos(), 0)
        partial = status["tool_specific"]["partial_split"]
        self.assertEqual((partial["index"], partial["step_id"], partial["action"], partial["total"], partial["ok"]), (0, "s0000", "road.connect", 3, 1))
        self.assertEqual([s["outcome"] for s in partial["substeps"]], ["complete"])
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)  # parent + sub-segment 1 only
        self.assertEqual(self.bridge.calls("GET", "/city/overview"), 3)
        self.assertEqual(self.read_status(), status)
        events = self.read_events()
        names = [e["event"] for e in events]
        self.assertNotIn("internal.error", names)
        self.assertNotIn("outcome_uncertain", json.dumps(status))
        pre = [e for e in events if e["event"] == "step.precheck_failed"]
        self.assertEqual(len(pre), 1)
        self.assertEqual((pre[0]["kind"], pre[0]["substep"], pre[0]["of"], pre[0]["already_complete"], pre[0]["detail"]), ("read_failure", 2, 3, 1, "split_cash_precheck_failed"))
        blocked_evt = [e for e in events if e["event"] == "blocked"]
        self.assertEqual([e["kind"] for e in blocked_evt], ["read_failure"])
        self.assertEqual(names[-1], "run.end")
        self.assertEqual(events[-1]["state"], "blocked")
        self.assertEqual(events[-1]["exit_code"], 4)

        # ---- plain rerun (no --from): resumes at sub-segment 2, nothing already built is re-sent
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "done")
        self.assertIsNone(status["blocked"])
        self.assertEqual(status["counts"]["complete"], 1)
        self.assertEqual(status["cursor"]["next_index"], 1)
        self.assertEqual(self.read_pos(), 1)
        self.assertEqual(status["last_result"]["outcome"], "complete")
        self.assertEqual(status["last_result"]["detail"], "split:3")
        self.assertEqual([s["outcome"] for s in status["last_result"]["substeps"]], ["complete", "complete", "complete"])
        self.assertNotIn("partial_split", status["tool_specific"])
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual(len(posts), 4)  # parent + s1 (first run) + s2 + s3 (resume): nothing replayed
        resumed = posts[2:]
        self.assertEqual([(p["params"]["z1"], p["params"]["z2"]) for p in resumed], [("106.667", "213.333"), ("213.333", "320")])
        for p in resumed:
            self.assertEqual(p["params"]["prefab"], "Medium Road")
            self.assertEqual(p["params"]["snap"], "8")
        self.assertEqual(self.bridge.calls("GET", "/city/overview"), 6)  # 3 first run + parent precheck + 2 sub prechecks
        events = self.read_events()
        resume_evt = [e for e in events if e["event"] == "split.resume_available"]
        self.assertEqual(len(resume_evt), 1)
        self.assertEqual((resume_evt[0]["index"], resume_evt[0]["already_complete"], resume_evt[0]["total"]), (0, 1, 3))
        splits = [e for e in events if e["event"] == "step.split"]
        self.assertEqual(splits[0]["substeps"][0]["step_id"], "s0000.s1")  # original plan event
        resumed_split = [e for e in splits if e.get("resumed_from") == 2]
        self.assertEqual(len(resumed_split), 1)
        self.assertEqual(resumed_split[0]["already_complete"], 1)
        self.assertEqual([s["step_id"] for s in resumed_split[0]["substeps"]], ["s0000.s2", "s0000.s3"])

    def test_overview_read_failure_variants_block_cleanly(self):
        variants = {
            "drop": DROP,
            "missing-money": {"cityName": "Testville", "population": 100},  # HTTP 200 without numeric money
        }
        for name, bad in variants.items():
            with self.subTest(variant=name):
                wd = self.tmpdir / f"wd-{name}"
                self.bridge.clear_requests()

                def overview(ctx):
                    if ctx.call_index == 3:
                        return bad
                    return dict(OVERVIEW_RICH, money=900000)

                self.bridge.route("GET", "/city/overview", overview)
                self.bridge.route("POST", "/build/road/connect", self._connect_script)
                steps = [road_step(x1=0, z1=0, x2=0, z2=320)]
                cp, status = self.run_steps(steps, workdir=wd)
                self.assertEqual(cp.returncode, 4, f"{name}: stdout={cp.stdout} stderr={cp.stderr}")
                self.assertNotIn("Traceback", cp.stderr, name)
                self.assertEqual(status["state"], "blocked")
                self.assertEqual(status["blocked"]["kind"], "read_failure")
                self.assertEqual(status["last_result"]["outcome"], "pending")
                self.assertEqual(status["last_result"]["detail"], "split_cash_precheck_failed")
                if name == "missing-money":
                    self.assertIn("no numeric money", status["last_result"]["error"])
                else:
                    self.assertIn("overview", status["last_result"]["error"])
                self.assertEqual(status["counts"]["unverified"], 0)
                self.assertEqual(status["counts"]["failed"], 0)
                self.assertEqual(status["tool_specific"]["partial_split"]["ok"], 1)
                self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)
                # Plain rerun with a healthy overview finishes only the remaining sub-segments.
                self.bridge.clear_requests()
                self.bridge.route("GET", "/city/overview", dict(OVERVIEW_RICH, money=900000))
                self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
                cp, status = self.run_steps(steps, workdir=wd)
                self.assertEqual(cp.returncode, 0, f"{name}: {cp.stderr}")
                self.assertEqual(status["last_result"]["detail"], "split:3")
                posts = self.bridge.requests_for("/build/road/connect", "POST")
                self.assertEqual([(p["params"]["z1"], p["params"]["z2"]) for p in posts], [("106.667", "213.333"), ("213.333", "320")], name)

    def test_overview_no_city_mid_split_records_prefix_and_resumes(self):
        def overview(ctx):
            if ctx.call_index == 3:
                return (409, {"error": NO_CITY})
            return dict(OVERVIEW_RICH, money=900000)

        self.bridge.route("GET", "/city/overview", overview)
        self.bridge.route("POST", "/build/road/connect", self._connect_script)
        steps = [road_step(x1=0, z1=0, x2=0, z2=320)]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 3, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "failed")
        self.assertIsNone(status["blocked"])
        last = status["last_result"]
        self.assertEqual((last["outcome"], last["detail"]), ("pending", "split_cash_precheck_no_city"))
        self.assertIn("no city", last["error"])
        self.assertEqual([s["outcome"] for s in last["substeps"]], ["complete"])
        self.assertEqual(last["split_progress"], {"completed": 1, "total": 3})
        self.assertEqual(status["counts"]["failed"], 0)
        self.assertEqual(status["counts"]["unverified"], 0)
        self.assertEqual(status["tool_specific"]["partial_split"]["ok"], 1)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)
        events = self.read_events()
        pre = [e for e in events if e["event"] == "step.precheck_failed"]
        self.assertEqual([(e["kind"], e["substep"], e["already_complete"]) for e in pre], [("no_city", 2, 1)])
        self.assertNotIn("blocked", [e["event"] for e in events])
        # City comes back: plain rerun continues with sub-segments 2 and 3 only.
        self.bridge.clear_requests()
        self.bridge.route("GET", "/city/overview", dict(OVERVIEW_RICH, money=900000))
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["last_result"]["detail"], "split:3")
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual([(p["params"]["z1"], p["params"]["z2"]) for p in posts], [("106.667", "213.333"), ("213.333", "320")])

    def test_split_reserve_pause_resumes_only_remaining_subsegments(self):
        calls = {"n": 0}

        def overview(ctx):
            calls["n"] += 1
            if calls["n"] == 3:
                return dict(OVERVIEW_RICH, money=100000)  # below the 250000 reserve before sub-segment 2
            return dict(OVERVIEW_RICH, money=800000)

        self.bridge.route("GET", "/city/overview", overview)
        self.bridge.route("POST", "/build/road/connect", self._connect_script)
        steps = [road_step(x1=0, z1=0, x2=0, z2=320)]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 5, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "paused_for_reserve")
        self.assertEqual(status["last_result"]["outcome"], "pending")
        self.assertEqual(status["last_result"]["detail"], "split_paused_at_reserve")
        self.assertEqual([s["outcome"] for s in status["last_result"]["substeps"]], ["complete"])
        self.assertEqual(status["tool_specific"]["partial_split"]["ok"], 1)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)
        # Lower reserve and rerun plainly: sub-segments 2 and 3 only.
        self.bridge.clear_requests()
        self.bridge.route("GET", "/city/overview", dict(OVERVIEW_RICH, money=800000))
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, status = self.run_steps(steps, "--reserve", "200000")
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["counts"]["complete"], 1)
        self.assertEqual(status["last_result"]["detail"], "split:3")
        self.assertNotIn("partial_split", status["tool_specific"])
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual([(p["params"]["z1"], p["params"]["z2"]) for p in posts], [("106.667", "213.333"), ("213.333", "320")])
        self.assertIn("split.resume_available", self.event_names())

    def test_split_stop_mid_split_then_resume_skips_built_prefix(self):
        wd = self.workdir

        def overview(ctx):
            if ctx.call_index == 2:  # sub-segment 1 about to be checked and sent
                (wd / "STOP").write_text("stop\n", encoding="utf-8")
            return dict(OVERVIEW_RICH, money=900000)

        self.bridge.route("GET", "/city/overview", overview)
        self.bridge.route("POST", "/build/road/connect", self._connect_script)
        steps = [road_step(x1=0, z1=0, x2=0, z2=320)]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 7, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["last_result"]["outcome"], "cancelled")
        self.assertEqual(status["last_result"]["detail"], "stop_during_split")
        self.assertEqual([s["outcome"] for s in status["last_result"]["substeps"]], ["complete"])
        self.assertEqual(status["tool_specific"]["partial_split"]["ok"], 1)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)  # parent rejected, sub 1 built
        (wd / "STOP").unlink()
        self.bridge.clear_requests()
        self.bridge.route("GET", "/city/overview", dict(OVERVIEW_RICH, money=900000))
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["last_result"]["detail"], "split:3")
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual([(p["params"]["z1"], p["params"]["z2"]) for p in posts], [("106.667", "213.333"), ("213.333", "320")])
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)

    def test_split_subsegment_busy_timeout_then_resume_skips_built_prefix(self):
        def connect(ctx):
            if ctx.call_index == 1:
                return (409, {"error": VALIDATION_ROAD})
            if ctx.call_index == 2:
                return ROAD_OK_CONNECT  # sub-segment 1 built
            return (409, {"error": BUSY})  # sub-segment 2 stays busy

        self.bridge.route("POST", "/build/road/connect", connect)
        self.bridge.route("GET", "/build/tools/status", lambda ctx: tools_body("CreateDefinitions", active="BridgeToolSystem"))
        steps = [road_step(x1=0, z1=0, x2=0, z2=320)]
        cp, status = self.run_steps(steps, "--busy-timeout-s", "0.12", "--busy-poll-s", "0.02")
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "tool_busy")
        last = status["last_result"]
        self.assertEqual(last["outcome"], "failed")
        self.assertEqual(last["detail"], "blocked_tool_busy")
        self.assertEqual([s["outcome"] for s in last["substeps"]], ["complete", "failed"])
        self.assertEqual(status["tool_specific"]["partial_split"]["ok"], 1)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 3)  # parent + s1 + the one busy s2
        # Tool recovers: plain rerun resumes with sub-segment 2 and 3 only.
        self.bridge.clear_requests()
        self.bridge.route("GET", "/build/tools/status", tools_body())
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, status = self.run_steps(steps, "--busy-timeout-s", "2", "--busy-poll-s", "0.02")
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["last_result"]["detail"], "split:3")
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual([(p["params"]["z1"], p["params"]["z2"]) for p in posts], [("106.667", "213.333"), ("213.333", "320")])

    def test_precheck_read_failure_before_first_subsegment_records_no_partial_split(self):
        def overview(ctx):
            if ctx.call_index == 2:  # right before sub-segment 1: nothing built yet
                return (500, {"error": "overview unavailable"})
            return dict(OVERVIEW_RICH, money=900000)

        def connect(ctx):
            if ctx.call_index in (1, 2):
                return (409, {"error": VALIDATION_ROAD})
            return ROAD_OK_CONNECT

        self.bridge.route("GET", "/city/overview", overview)
        self.bridge.route("POST", "/build/road/connect", connect)
        steps = [road_step(x1=0, z1=0, x2=0, z2=320)]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "read_failure")
        self.assertEqual(status["last_result"]["outcome"], "pending")
        self.assertEqual(status["last_result"]["detail"], "split_cash_precheck_failed")
        self.assertEqual(status["last_result"]["substeps"], [])
        self.assertEqual(status["last_result"]["split_progress"], {"completed": 0, "total": 3})
        self.assertNotIn("partial_split", status["tool_specific"])
        self.assertEqual(status["counts"]["unverified"], 0)
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)  # only the rejected parent
        # Nothing was built, so the next run starts over: parent (rejected again) + all 3 sub-segments.
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["last_result"]["detail"], "split:3")
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual(
            [(p["params"]["z1"], p["params"]["z2"]) for p in posts],
            [("0", "320"), ("0", "320"), ("0", "106.667"), ("106.667", "213.333"), ("213.333", "320")],
        )

    def test_crash_mid_split_resumes_from_recorded_prefix_only_after_explicit_from(self):
        steps = [road_step(x1=0, z1=0, x2=0, z2=320)]
        q = self.write_queue(steps, name="crash-split.json")
        sha = sha256_bytes(q.read_bytes())
        self.workdir.mkdir(parents=True, exist_ok=True)
        old = {
            "tool": "runsteps",
            "state": "running",
            "queue": {"file": str(q), "sha256": sha, "total": 1},
            "cursor": {"next_index": 0, "in_flight_index": 0, "in_flight_step_id": "s0000", "parent_split_of": None},
            "blocked": None,
            "tool_specific": {
                "partial_split": {
                    "index": 0, "step_id": "s0000", "action": "road.connect", "total": 3, "ok": 1,
                    "substeps": [{"substep": 1, "step_id": "s0000.s1", "outcome": "complete", "http_status": 200}],
                }
            },
        }
        (self.workdir / "status.json").write_text(json.dumps(old), encoding="utf-8")
        (self.workdir / "queue.pos").write_text("0\n", encoding="utf-8")
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        # A crashed run is still refused without --from (in-flight outcome unknown) and nothing is sent.
        cp, _ = self.run_steps(queue=q)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(self.bridge.requests, [])
        self.assertEqual(self.read_status(), old)  # refusal leaves the crashed status untouched
        # After verifying the in-flight sub-segment did NOT take effect, --from 0 resumes with
        # the recorded prefix: only sub-segments 2 and 3 are sent (route always succeeds, so a
        # re-sent parent road would show up as z1=0,z2=320 in the request log).
        cp, status = self.run_steps(None, "--from", "0", queue=q)
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["last_result"]["detail"], "split:3")
        self.assertEqual([s["outcome"] for s in status["last_result"]["substeps"]], ["complete", "complete", "complete"])
        self.assertEqual(status["counts"]["complete"], 1)
        self.assertNotIn("partial_split", status["tool_specific"])
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual([(p["params"]["z1"], p["params"]["z2"]) for p in posts], [("106.667", "213.333"), ("213.333", "320")])

    def test_partial_split_descriptor_ignored_when_queue_changed(self):
        def overview(ctx):
            if ctx.call_index == 3:
                return dict(OVERVIEW_RICH, money=100000)
            return dict(OVERVIEW_RICH, money=800000)

        self.bridge.route("GET", "/city/overview", overview)
        self.bridge.route("POST", "/build/road/connect", self._connect_script)
        qa = self.write_queue([road_step(x1=0, z1=0, x2=0, z2=320)], name="qa.json")
        cp, status = self.run_steps(None, "--reserve", "250000", queue=qa)
        self.assertEqual(cp.returncode, 5, cp.stderr)
        self.assertEqual(status["tool_specific"]["partial_split"]["ok"], 1)
        # Queue file changes (same parent road + an extra step): the sha256 differs, so the
        # old partial descriptor must not be trusted against the new queue.
        qb = self.write_queue([road_step(x1=0, z1=0, x2=0, z2=320), place_step(x=5, z=6)], name="qb.json")
        self.bridge.clear_requests()
        self.bridge.route("GET", "/city/overview", dict(OVERVIEW_RICH, money=800000))
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        self.bridge.route("POST", "/build/place", PLACE_OK)
        cp, status = self.run_steps(None, "--from", "0", "--reserve", "200000", queue=qb)
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "done")
        names = self.event_names()
        self.assertIn("queue.changed", names)
        self.assertNotIn("split.resume_available", names)
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual(len(posts), 1)  # the full parent road was sent again; no stale descriptor reuse
        self.assertEqual((posts[0]["params"]["z1"], posts[0]["params"]["z2"]), ("0", "320"))
        road_ends = [e for e in self.read_events() if e["event"] == "step.end" and e.get("action") == "road.connect"]
        self.assertEqual([e["detail"] for e in road_ends], ["split_paused_at_reserve", "built"])  # first run paused; second run re-sent the parent
        self.assertEqual(self.bridge.calls("POST", "/build/place"), 1)


# --------------------------------------------------------------------------- reserve


class RunstepsReserveTests(BridgeCase):
    def test_cash_reserve_alias_and_reserve_zero_allows_spending(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        cp, status = self.run_steps([place_step()], "--cash-reserve", "2000000")
        self.assertEqual(cp.returncode, 5, cp.stderr)
        self.assertEqual(status["state"], "paused_for_reserve")
        self.assertEqual(status["cash"]["reserve"], 2000000)
        self.assertEqual(self.bridge.posts(), [])
        cp, status = self.run_steps([place_step()], "--cash-reserve", "0", workdir=self.tmpdir / "wd-zero")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")

    def test_reserve_precheck_pauses_before_any_write(self):
        self.bridge.route("GET", "/city/overview", dict(OVERVIEW_RICH, money=200000))
        self.bridge.route("POST", "/build/road/connect", ROAD_OK_CONNECT)
        cp, status = self.run_steps([road_step(), road_step(x2=50)])
        self.assertEqual(cp.returncode, 5, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "paused_for_reserve")
        self.assertIsNone(status["blocked"])
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertEqual(status["cash"]["money"], 200000)
        self.assertEqual(status["cash"]["reserve"], 250000)
        self.assertIs(status["cash"]["floor_ok"], False)
        self.assertEqual(self.bridge.posts(), [])
        self.assertEqual(self.read_pos(), 0)
        self.assertIn("cash.pause", self.event_names())
        self.assertNotIn("step.start", self.event_names())
        self.assertIsNone(status["last_result"])

    def test_tile_buy_money_after_below_reserve_pauses_then_resumes_with_lower_reserve(self):
        self.bridge.route("POST", "/city/tiles/buy", {"purchased": 1, "tiles": [{"index": 4, "version": 2}], "cost": 1214009, "moneyAfter": 240000, "permitsRemaining": 0})
        self.bridge.route("POST", "/build/place", PLACE_OK)

        def overview(ctx):
            money = 240000 if ctx.bridge.calls("POST", "/city/tiles/buy") > 0 else 1454009
            return dict(OVERVIEW_RICH, money=money)

        self.bridge.route("GET", "/city/overview", overview)
        steps = [
            {"id": "buy", "action": "tile.buy", "params": {"tiles": ["4:2"]}},
            {"id": "clinic", "action": "place.building", "params": {"prefab": "Small Clinic", "x": 50, "z": 60}},
        ]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 5, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "paused_for_reserve")
        self.assertEqual(status["cursor"]["next_index"], 1)
        self.assertIsNone(status["cursor"]["in_flight_index"])
        self.assertEqual(self.read_pos(), 1)
        self.assertEqual(status["counts"]["complete"], 1)
        self.assertEqual(status["last_result"]["step_id"], "buy")
        self.assertEqual(status["last_result"]["outcome"], "complete")
        self.assertEqual(status["last_result"]["money_after"], 240000)
        self.assertEqual(status["cash"]["money"], 240000)
        self.assertIs(status["cash"]["floor_ok"], False)
        self.assertEqual(self.bridge.calls("POST", "/city/tiles/buy"), 1)
        self.assertEqual(self.bridge.calls("POST", "/build/place"), 0)
        names = self.event_names()
        self.assertIn("cash.pause", names)
        pause = [e for e in self.read_events() if e["event"] == "cash.pause"][0]
        self.assertEqual(pause["index"], 1)
        self.assertIn("below the reserve", pause["message"])
        # Lower reserve to 200000: auto-resume from cursor 1, the tile purchase is not repeated.
        self.bridge.clear_requests()
        cp, status = self.run_steps(steps, "--reserve", "200000")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["counts"]["complete"], 1)
        self.assertEqual(status["cursor"]["next_index"], 2)
        self.assertEqual(self.bridge.calls("POST", "/city/tiles/buy"), 0)
        self.assertEqual(self.bridge.calls("POST", "/build/place"), 1)
        self.assertEqual(self.read_pos(), 2)

    def test_reserve_checked_before_each_split_subsegment(self):
        overviews = iter([dict(OVERVIEW_RICH, money=900000), dict(OVERVIEW_RICH, money=800000), dict(OVERVIEW_RICH, money=100000)])

        def overview(ctx):
            return next(overviews, dict(OVERVIEW_RICH, money=100000))

        def connect(ctx):
            if ctx.call_index == 1:
                return (409, {"error": VALIDATION_ROAD})
            return ROAD_OK_CONNECT

        self.bridge.route("GET", "/city/overview", overview)
        self.bridge.route("POST", "/build/road/connect", connect)
        cp, status = self.run_steps([road_step(x1=0, z1=0, x2=0, z2=320)])
        self.assertEqual(cp.returncode, 5, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "paused_for_reserve")
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertEqual(status["last_result"]["outcome"], "pending")
        self.assertEqual(status["last_result"]["detail"], "split_paused_at_reserve")
        self.assertEqual([s["outcome"] for s in status["last_result"]["substeps"]], ["complete"])
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 2)
        self.assertEqual(self.bridge.calls("GET", "/city/overview"), 3)
        self.assertEqual(status["cash"]["money"], 100000)


# --------------------------------------------------------------------------- STOP / signals


class RunstepsStopTests(BridgeCase):
    def test_stop_file_between_steps_exits_7_then_resumes(self):
        self.bridge.route("POST", "/build/place", PLACE_OK)
        wd = self.workdir

        def place(ctx):
            if ctx.call_index == 1:
                (wd / "STOP").write_text("stop\n", encoding="utf-8")
            return PLACE_OK

        self.bridge.route("POST", "/build/place", place)
        steps = [place_step(x=1), place_step(x=2), place_step(x=3)]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 7, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "cancelled")
        self.assertIsNone(status["blocked"])
        self.assertEqual(status["cursor"]["next_index"], 1)
        self.assertEqual(self.read_pos(), 1)
        self.assertEqual(status["counts"]["complete"], 1)
        self.assertEqual(self.bridge.calls("POST", "/build/place"), 1)
        names = self.event_names()
        self.assertIn("stop.requested", names)
        self.assertIn("run.cancel", names)
        self.assertEqual(names.count("step.start"), 1)
        # Remove STOP and rerun: resumes at step index 1 without --from.
        (wd / "STOP").unlink()
        self.bridge.clear_requests()
        self.bridge.route("POST", "/build/place", PLACE_OK)
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual([p["params"]["x"] for p in self.bridge.requests_for("/build/place", "POST")], ["2", "3"])
        self.assertEqual(status["cursor"]["next_index"], 3)
        self.assertEqual(self.read_pos(), 3)

    def test_stop_file_before_first_step_sends_nothing(self):
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "STOP").write_text("", encoding="utf-8")
        self.bridge.route("POST", "/build/place", PLACE_OK)
        cp, status = self.run_steps([place_step()])
        self.assertEqual(cp.returncode, 7, cp.stderr)
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertEqual(self.bridge.posts(), [])
        self.assertIn("stop.requested", self.event_names())

    def test_stop_during_busy_wait_cancels(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": BUSY}))
        self.bridge.route("GET", "/build/tools/status", lambda ctx: tools_body("CreateDefinitions", active="BridgeToolSystem"))
        q = self.write_queue([road_step()])
        args = ["--bridge-url", self.bridge.url, "--workdir", str(self.workdir), "--queue", str(q), "--json", "--no-fsync", "--busy-timeout-s", "30", "--busy-poll-s", "0.03"]
        proc = self.popen_tool("cs2_helpers.runsteps", args)
        try:
            events_file = self.workdir / "events.jsonl"
            self.assertTrue(wait_for(lambda: events_file.exists() and '"busy.wait"' in events_file.read_text(encoding="utf-8"), timeout=10), "busy.wait event never appeared")
            (self.workdir / "STOP").write_text("stop\n", encoding="utf-8")
            out, err = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        self.assertEqual(proc.returncode, 7, f"stdout={out} stderr={err}")
        status = json.loads(out)
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertIsNone(status["blocked"])
        self.assertEqual(status["last_result"]["outcome"], "cancelled")
        self.assertEqual(status["last_result"]["detail"], "stop_during_busy_wait")
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)
        self.assertEqual(self.read_pos(), 0)

    def test_signal_during_inflight_write_waits_then_exits_7(self):
        def slow(ctx):
            time.sleep(0.7)
            return ROAD_OK_CONNECT

        self.bridge.route("POST", "/build/road/connect", slow)
        q = self.write_queue([road_step(), road_step(x2=50)])
        args = ["--bridge-url", self.bridge.url, "--workdir", str(self.workdir), "--queue", str(q), "--json", "--no-fsync"]
        proc = self.popen_tool("cs2_helpers.runsteps", args)
        try:
            self.assertTrue(wait_for(lambda: self.bridge.calls("POST", "/build/road/connect") >= 1, timeout=10), "POST never arrived")
            time.sleep(0.15)
            if os.name == "nt":
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                proc.send_signal(signal.SIGINT)
            out, err = proc.communicate(timeout=20)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        self.assertEqual(proc.returncode, 7, f"rc={proc.returncode} stdout={out} stderr={err}")
        self.assertNotIn("Traceback", err)
        status = json.loads(out)
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["cursor"]["next_index"], 1)
        self.assertEqual(status["counts"]["complete"], 1)  # the in-flight write was awaited and recorded
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 1)  # step 2 never sent
        self.assertEqual(self.read_pos(), 1)
        names = self.event_names()
        self.assertIn("stop.requested", names)
        self.assertIn("run.cancel", names)
        stop_evt = [e for e in self.read_events() if e["event"] == "stop.requested"][0]
        self.assertTrue(str(stop_evt["source"]).startswith("signal:"))

    def test_stop_during_grid_poll_sends_cancel(self):
        wd = self.workdir

        def grid_status(ctx):
            if ctx.call_index == 1:
                (wd / "STOP").write_text("stop\n", encoding="utf-8")
                return {"id": 7, "state": "running", "counts": {}}
            return {"id": 7, "state": "cancelled", "counts": {"total": 4, "ok": 1, "failed": 0, "skipped": 0, "cancelled": 3}, "error": None}

        self.bridge.route("POST", "/build/grid", {"jobId": 7, "state": "queued"})
        self.bridge.route("GET", "/build/grid/status", grid_status)
        self.bridge.route("POST", "/build/grid/cancel", {"id": 7, "state": "cancelled"})
        step = {"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "dz": 150, "minor": "Medium Road", "poll_s": 0.02, "timeout_s": 10}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 7, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "cancelled")
        cancel_posts = self.bridge.requests_for("/build/grid/cancel", "POST")
        self.assertEqual(len(cancel_posts), 1)
        self.assertEqual(cancel_posts[0]["params"], {"id": "7"})
        self.assertEqual(status["last_result"]["outcome"], "cancelled")
        self.assertEqual(status["last_result"]["detail"], "job_cancel_requested")
        self.assertEqual(status["last_result"]["job_final"]["state"], "cancelled")
        self.assertEqual(status["job"]["state"], "cancelled")
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertEqual(self.read_pos(), 0)
        self.assertIn("job.cancelled", self.event_names())
        self.assertEqual(self.bridge.calls("POST", "/build/grid"), 1)

    def test_stop_during_sim_poll_cancels_sim(self):
        wd = self.workdir
        flag = {"cancelled": False}

        def sim_run(ctx):
            if ctx.params.get("cancel") == "true":
                flag["cancelled"] = True
                return {"cancelled": True, "paused": True}
            return {"running": True, "inGameHours": 1, "speed": 4, "startFrame": 100, "targetFrame": 200, "dismissPopups": False, "dismissedNow": 0, "forcedPause": None}

        def state(ctx):
            if ctx.call_index == 1:
                return state_body(True, 100, None)  # preflight
            if flag["cancelled"]:
                return state_body(True, 130, None)
            if ctx.call_index == 2:
                (wd / "STOP").write_text("stop\n", encoding="utf-8")
            return state_body(False, 130, None)

        self.bridge.route("POST", "/sim/run", sim_run)
        self.bridge.route("GET", "/state", state)
        step = {"action": "sim.run", "params": {"hours": 1, "speed": 4, "poll_s": 0.02, "timeout_s": 10}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 7, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "cancelled")
        sim_posts = self.bridge.requests_for("/sim/run", "POST")
        self.assertEqual(len(sim_posts), 2)
        self.assertEqual(sim_posts[1]["params"], {"cancel": "true"})
        self.assertEqual(status["last_result"]["outcome"], "cancelled")
        self.assertEqual(status["last_result"]["detail"], "sim_cancelled")
        self.assertEqual(status["last_result"]["sim"]["reason"], "stop_requested")
        self.assertEqual(status["cursor"]["next_index"], 0)


# --------------------------------------------------------------------------- circuit breaker


class RunstepsCircuitBreakerTests(BridgeCase):
    def test_third_failed_road_in_tile_blocks_fourth_other_tile_unaffected(self):
        calls = {"n": 0}

        def connect(ctx):
            calls["n"] += 1
            if calls["n"] <= 3:
                return (409, {"error": VALIDATION_ROAD})
            return ROAD_OK_CONNECT

        self.bridge.route("POST", "/build/road/connect", connect)
        steps = [
            {"id": "t1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 100, "z1": 100, "x2": 200, "z2": 100}},
            {"id": "t2", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 100, "z1": 200, "x2": 200, "z2": 200}},
            {"id": "t3", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 100, "z1": 300, "x2": 200, "z2": 300}},
            {"id": "t4-skip", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 100, "z1": 400, "x2": 200, "z2": 400}},
            {"id": "other", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 700, "z1": 700, "x2": 800, "z2": 700}},
        ]
        cp, status = self.run_steps(steps, "--max-fails-per-tile", "3")
        self.assertEqual(cp.returncode, 6, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "failed")
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 4)  # the skipped step sent nothing
        self.assertEqual(status["counts"], {"complete": 1, "exists": 0, "skipped": 1, "failed": 3, "unverified": 0})
        self.assertEqual(status["cursor"]["next_index"], 5)
        self.assertEqual(self.read_pos(), 5)
        # The skipped step was never requested and did not even read /city/overview.
        posts = self.bridge.requests_for("/build/road/connect", "POST")
        self.assertEqual([(p["params"]["x1"], p["params"]["z1"]) for p in posts], [("100", "100"), ("100", "200"), ("100", "300"), ("700", "700")])
        self.assertEqual(self.bridge.calls("GET", "/city/overview"), 4)
        names = self.event_names()
        self.assertIn("tile.blocked", names)
        skipped_evt = [e for e in self.read_events() if e["event"] == "step.end" and e.get("outcome") == "skipped"]
        self.assertEqual(len(skipped_evt), 1)
        self.assertEqual(skipped_evt[0]["step_id"], "t4-skip")
        self.assertEqual(skipped_evt[0]["skip_reason"], "tile_blocked")
        self.assertFalse(any(e["event"] == "step.start" and e.get("step_id") == "t4-skip" for e in self.read_events()))
        last = status["last_result"]
        self.assertEqual(last["step_id"], "other")
        self.assertEqual(last["outcome"], "complete")

    def test_split_partial_failure_counts_toward_tile_breaker(self):
        # Three parents in the same bucket: each validation-rejected then split 1/2 (second half rejected).
        def connect(ctx):
            # call pattern per parent: (parent -> validation), (sub1 -> ok), (sub2 -> validation)
            phase = (ctx.call_index - 1) % 3
            if phase == 0:
                return (409, {"error": VALIDATION_ROAD})
            if phase == 1:
                return ROAD_OK_CONNECT
            return (409, {"error": VALIDATION_ROAD})

        self.bridge.route("POST", "/build/road/connect", connect)
        step = {"action": "road.connect", "params": {"prefab": "Medium Road", "x1": 100, "z1": 100, "x2": 220, "z2": 100}}  # 120 m? too short; use 200 m
        step["params"].update({"x2": 300})  # 200 m -> splits into 2 x 100 m, midpoint still (200,100) in tile (0,0)
        steps = [dict(step, id=f"p{i}") for i in range(4)]
        cp, status = self.run_steps(steps, "--max-fails-per-tile", "3")
        self.assertEqual(cp.returncode, 6, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["counts"], {"complete": 0, "exists": 0, "skipped": 1, "failed": 3, "unverified": 0})
        # each of the 3 attempted parents sent 3 requests (parent + 2 substeps); the 4th was skipped
        self.assertEqual(self.bridge.calls("POST", "/build/road/connect"), 9)
        self.assertEqual([e["step_id"] for e in self.read_events() if e["event"] == "step.end" and e.get("outcome") == "split"], ["p0", "p1", "p2"])
        self.assertEqual([e["step_id"] for e in self.read_events() if e["event"] == "step.end" and e.get("outcome") == "skipped"], ["p3"])


# --------------------------------------------------------------------------- grid / sim / save / failures


class RunstepsLongActionsTests(BridgeCase):
    def test_grid_failed_job_is_step_failure_exit_6(self):
        self.bridge.route("POST", "/build/grid", {"jobId": 9, "state": "queued"})
        self.bridge.route(
            "GET",
            "/build/grid/status",
            {"id": 9, "state": "running", "counts": {"total": 5, "ok": 1, "failed": 1, "pending": 3}, "error": None},
            {"id": 9, "state": "failed", "error": "road tool stuck at piece 2", "summary": "1 ok, 1 failed", "counts": {"total": 5, "ok": 1, "failed": 1, "skipped": 0, "pending": 3}},
        )
        step = {"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "dz": 150, "minor": "Medium Road", "poll_s": 0.02, "timeout_s": 5}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 6, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["counts"]["failed"], 1)
        last = status["last_result"]
        self.assertEqual(last["outcome"], "failed")
        self.assertEqual(last["detail"], "grid_failed")
        self.assertIn("road tool stuck at piece 2", last["error"])
        self.assertEqual(last["job_final"]["state"], "failed")
        self.assertEqual(last["job_final"]["error"], "road tool stuck at piece 2")
        self.assertEqual(last["job_final"]["counts"]["failed"], 1)
        self.assertEqual(status["job"]["state"], "failed")
        self.assertEqual(status["job"]["id"], 9)

    def test_grid_poll_timeout_is_uncertain_and_does_not_cancel(self):
        self.bridge.route("POST", "/build/grid", {"jobId": 11, "state": "queued"})
        self.bridge.route("GET", "/build/grid/status", {"id": 11, "state": "running", "counts": {}})
        step = {"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "dz": 150, "minor": "Medium Road", "poll_s": 0.02, "timeout_s": 0.12}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        self.assertIn("may still be running", status["blocked"]["detail"])
        self.assertEqual(status["last_result"]["outcome"], "unverified")
        self.assertEqual(status["last_result"]["detail"], "job_poll_timeout")
        self.assertEqual(status["counts"]["unverified"], 1)
        self.assertEqual(status["job"]["id"], 11)
        self.assertEqual(status["job"]["state"], "running")
        self.assertEqual(self.bridge.calls("POST", "/build/grid/cancel"), 0)
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.bridge.clear_requests()
        cp, _ = self.run_steps([step])
        self.assertEqual(cp.returncode, 4)
        self.assertEqual(self.bridge.requests, [])

    def test_grid_external_cancel_exit_7_not_replayed(self):
        self.bridge.route("POST", "/build/grid", {"jobId": 12, "state": "queued"})
        self.bridge.route("GET", "/build/grid/status", {"id": 12, "state": "cancelled", "counts": {"total": 3, "ok": 1, "cancelled": 2}})
        step = {"action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 300, "z1": 300, "dx": 150, "dz": 150, "minor": "Medium Road", "poll_s": 0.02, "timeout_s": 2}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 7, cp.stderr)
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["last_result"]["outcome"], "cancelled")
        self.assertEqual(status["last_result"]["detail"], "job_cancelled")
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertEqual(self.bridge.calls("POST", "/build/grid/cancel"), 0)

    def _sim_bridge(self, wd=None):
        flag = {"cancelled": False}

        def sim_run(ctx):
            if ctx.params.get("cancel") == "true":
                flag["cancelled"] = True
                return {"cancelled": True, "paused": True}
            forced = "popup" if flag.get("popup_on_start") else None
            return {"running": True, "inGameHours": 1, "speed": 4, "startFrame": 1000, "targetFrame": 11917, "dismissPopups": bool(flag.get("dismiss")), "dismissedNow": 0, "forcedPause": forced}

        def state(ctx):
            if flag["cancelled"]:
                return state_body(True, 1500, None)
            return flag["state_fn"](ctx)

        self.bridge.route("POST", "/sim/run", sim_run)
        self.bridge.route("GET", "/state", state)
        return flag

    def test_sim_run_step_popup_blocks_exit_4(self):
        flag = self._sim_bridge()
        flag["state_fn"] = lambda ctx: state_body(True, 1000, None) if ctx.call_index == 1 else state_body(False, 1200, "popup")
        step = {"action": "sim.run", "params": {"hours": 1, "speed": 4, "poll_s": 0.02, "timeout_s": 5}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "popup")
        self.assertEqual(status["counts"]["failed"], 0)
        self.assertEqual(status["last_result"]["outcome"], "failed")
        self.assertEqual(status["last_result"]["detail"], "blocked_popup")
        posts = self.bridge.requests_for("/sim/run", "POST")
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[1]["params"], {"cancel": "true"})
        self.assertEqual(status["cursor"]["next_index"], 0)

    def test_sim_run_step_timeout_cancels_and_blocks_sim_timeout(self):
        flag = self._sim_bridge()
        flag["state_fn"] = lambda ctx: state_body(True, 1000, None) if ctx.call_index == 1 else state_body(False, 1100, None)
        step = {"action": "sim.run", "params": {"hours": 1, "speed": 4, "poll_s": 0.02, "timeout_s": 0.12}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "sim_timeout")
        self.assertEqual(status["last_result"]["detail"], "blocked_sim_timeout")
        self.assertEqual(status["counts"]["failed"], 0)
        posts = self.bridge.requests_for("/sim/run", "POST")
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[1]["params"], {"cancel": "true"})
        self.assertEqual(status["job"]["state"], "timeout")

    def test_sim_run_step_success_with_dismiss_popups_flag(self):
        flag = self._sim_bridge()
        seq = [state_body(True, 1000, None), state_body(False, 1500, None), state_body(True, 11917, None)]

        def state_fn(ctx):
            return seq[min(ctx.call_index - 1, len(seq) - 1)]

        flag["state_fn"] = state_fn
        step = {"action": "sim.run", "params": {"hours": 1, "speed": 6, "dismissPopups": True, "poll_s": 0.02, "timeout_s": 5}}
        cp, status = self.run_steps([step])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["last_result"]["outcome"], "complete")
        self.assertEqual(status["last_result"]["detail"], "sim_paused_at_target")
        self.assertEqual(status["last_result"]["sim"], {"start_frame": 1000, "target_frame": 11917, "end_frame": 11917, "reason": "paused_at_target"})
        posts = self.bridge.requests_for("/sim/run", "POST")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["params"], {"hours": "1", "speed": "6", "dismissPopups": "true"})
        self.assertEqual(status["job"]["kind"], "sim")
        self.assertEqual(status["job"]["state"], "done")

    def test_save_unconfirmed_is_complete_with_warn_event(self):
        self.bridge.route("POST", "/game/save", {"saving": True, "name": "never-appears-r1"})
        self.bridge.route("GET", "/game/saves", {"count": 1, "saves": [{"id": "x", "name": "some other save"}]})
        cp, status = self.run_steps([{"action": "save", "params": {"name": "never-appears-r1"}}], "--save-confirm-wait-s", "0.02", "--save-confirm-timeout-s", "0.08", "--save-confirm-interval-s", "0.03")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["counts"]["complete"], 1)
        self.assertEqual(status["last_result"]["outcome"], "complete")
        self.assertEqual(status["last_result"]["detail"], "save_unconfirmed")
        self.assertIsNone(status["blocked"])
        events = self.read_events()
        warn = [e for e in events if e["event"] == "save.unconfirmed"]
        self.assertEqual(len(warn), 1)
        self.assertEqual(warn[0]["level"], "warn")
        self.assertGreaterEqual(self.bridge.calls("GET", "/game/saves"), 2)
        self.assertEqual(status["job"]["state"], "unconfirmed")

    def test_toggle_400_fails_permanently_without_retry(self):
        self.bridge.route("POST", "/build/toggle", (400, {"error": "this building has no operating-status toggle (vanilla only offers it for city service buildings/upgrades)"}))
        cp, status = self.run_steps([{"action": "toggle", "params": {"index": 1, "version": 2}}])
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(self.bridge.calls("POST", "/build/toggle"), 1)
        self.assertEqual(status["counts"]["failed"], 1)
        self.assertEqual(status["last_result"]["http_status"], 400)

    def test_toggle_without_enabled_flips(self):
        self.bridge.route("POST", "/build/toggle", {"ok": True, "inactive": False, "enabled": True, "optionMask": 0, "note": "flipped"})
        cp, status = self.run_steps([{"action": "toggle", "params": {"index": 1, "version": 2}}])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        req = self.bridge.requests_for("/build/toggle", "POST")[0]
        self.assertNotIn("enabled", req["params"])
        self.assertEqual(status["last_result"]["detail"], "enabled")
        self.assertEqual(status["last_result"]["response"]["enabled"], True)

    def test_tile_buy_count_mismatch_is_uncertain(self):
        self.bridge.route("POST", "/city/tiles/buy", {"purchased": 1, "tiles": [{"index": 1, "version": 1}], "cost": 100, "moneyAfter": 999900, "permitsRemaining": 1})
        cp, status = self.run_steps([{"action": "tile.buy", "params": {"tiles": ["1:1", "2:1"]}}])
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(status["last_result"]["detail"], "purchase_count_mismatch")

    def test_critical_step_failure_aborts_immediately(self):
        self.bridge.route("POST", "/build/road/connect", (409, {"error": VALIDATION_ROAD}))
        self.bridge.route("POST", "/build/place", PLACE_OK)
        steps = [road_step(x2=50, critical=True), place_step()]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["counts"]["failed"], 1)
        self.assertEqual(status["cursor"]["next_index"], 1)
        self.assertEqual(self.read_pos(), 1)
        self.assertEqual(self.bridge.calls("POST", "/build/place"), 0)
        self.assertIn("critical", status["message"])

    def test_noncritical_failure_continues_and_run_ends_failed(self):
        self.bridge.route("POST", "/build/place", (409, {"error": VALIDATION_OP}), PLACE_OK)
        steps = [place_step(x=1, id="bad"), place_step(x=2, id="good")]
        cp, status = self.run_steps(steps)
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["counts"], {"complete": 1, "exists": 0, "skipped": 0, "failed": 1, "unverified": 0})
        self.assertEqual(status["cursor"]["next_index"], 2)
        self.assertEqual(status["last_result"]["step_id"], "good")
        self.assertEqual(status["last_result"]["outcome"], "complete")
        ends = [e for e in self.read_events() if e["event"] == "step.end"]
        self.assertEqual([(e["step_id"], e["outcome"]) for e in ends], [("bad", "failed"), ("good", "complete")])
        self.assertEqual(self.read_pos(), 2)

    def test_dry_run_is_zero_post_and_writes_nothing(self):
        q = self.write_queue([road_step(), place_step(), {"action": "save", "params": {"name": "x"}}])
        wd = self.tmpdir / "dry-wd"
        cp, plan = self.run_steps(None, "--dry-run", queue=q, workdir=wd)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(plan["schema"], "cs2-helpers/plan-v1")
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["total"], 3)
        self.assertEqual([s["index"] for s in plan["steps"]], [0, 1, 2])
        self.assertEqual([s["action"] for s in plan["steps"]], ["road.connect", "place.building", "save"])
        self.assertTrue(all(s["method"] == "POST" for s in plan["steps"]))
        self.assertEqual(plan["steps"][0]["path"], "/build/road/connect")
        # Only /ping and /state were read; no POST at all.
        self.assertEqual(self.bridge.posts(), [])
        self.assertEqual(sorted(r["path"] for r in self.bridge.requests), ["/ping", "/state"])
        self.assertFalse(wd.exists())
        # --from shifts the plan
        self.bridge.clear_requests()
        cp, plan = self.run_steps(None, "--dry-run", "--from", "1", queue=q, workdir=wd)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual([s["index"] for s in plan["steps"]], [1, 2])
        self.assertEqual(plan["start_index"], 1)
        # Invalid queue under --dry-run still exits 2 with zero requests.
        self.bridge.clear_requests()
        bad = [{"action": "nope", "params": {}}]
        cp, _ = self.run_steps(bad, "--dry-run", workdir=wd)
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(self.bridge.requests, [])
        # Preflight failure under --dry-run exits 3.
        self.bridge.route("GET", "/ping", {"ok": True, "mod": "SomethingElse", "version": "0", "gameMode": "Game", "isLoading": False})
        cp, _ = self.run_steps(None, "--dry-run", queue=q, workdir=wd)
        self.assertEqual(cp.returncode, 3)
        self.assertEqual(self.bridge.posts(), [])
        self.assertFalse(wd.exists())

    def test_preflight_failures_exit_3(self):
        # No city loaded
        self.bridge.route("GET", "/state", state_body(city=False))
        cp, status = self.run_steps([place_step()])
        self.assertEqual(cp.returncode, 3, cp.stderr)
        self.assertEqual(status["state"], "failed")
        self.assertIn("no city", status["message"])
        self.assertEqual(self.bridge.posts(), [])
        self.assertEqual(self.read_pos(), None)  # queue.pos untouched on preflight failure
        # Wrong mod on /ping
        self.bridge.route("GET", "/state", state_body())
        self.bridge.route("GET", "/ping", {"ok": True, "mod": "NotCS2", "version": "1", "gameMode": "Game", "isLoading": False})
        cp, status = self.run_steps([place_step()], workdir=self.tmpdir / "wd2")
        self.assertEqual(cp.returncode, 3, cp.stderr)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(self.bridge.posts(), [])
        # Editor mode is not a loaded city in game mode
        self.bridge.route("GET", "/ping", {"ok": True, "mod": "CS2MCP", "version": "0.9.0", "gameMode": "Game", "isLoading": False})
        self.bridge.route("GET", "/state", state_body(mode="Editor"))
        cp, status = self.run_steps([place_step()], workdir=self.tmpdir / "wd3")
        self.assertEqual(cp.returncode, 3, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])

    def test_no_city_mid_run_exits_3(self):
        self.bridge.route("POST", "/build/place", (409, {"error": NO_CITY}))
        cp, status = self.run_steps([place_step()])
        self.assertEqual(cp.returncode, 3, cp.stderr)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["last_result"]["detail"], "no_city")
        self.assertEqual(status["cursor"]["next_index"], 0)
        self.assertEqual(status["counts"]["failed"], 1)

    def test_bridge_unreachable_before_write_exits_3(self):
        q = self.write_queue([place_step()])
        self.bridge.stop()
        cp, _ = self.run_steps(None, "--http-timeout-s", "2", queue=q)
        self.assertEqual(cp.returncode, 3, cp.stderr)
        status = self.read_status()
        self.assertEqual(status["state"], "failed")
        self.assertIn("preflight failed", status["message"])


# --------------------------------------------------------------------------- locks


class LockTests(BridgeCase):
    def test_lock_held_exits_4_without_touching_owner_state(self):
        self.workdir.mkdir(parents=True, exist_ok=True)
        lock = {"pid": os.getpid(), "tool": "grow", "run_id": "other-run", "started_at": "2026-01-01T00:00:00+08:00"}
        (self.workdir / ".lock").write_text(json.dumps(lock), encoding="utf-8")
        (self.workdir / "status.json").write_text(json.dumps({"tool": "grow", "state": "running", "cursor": {"next_index": 5}}), encoding="utf-8")
        q = self.write_queue([place_step()])
        cp, status = self.run_steps(queue=q)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "lock_held")
        self.assertIs(status["persisted"], False)
        self.assertEqual(self.bridge.requests, [])
        self.assertEqual(json.loads((self.workdir / ".lock").read_text(encoding="utf-8")), lock)
        self.assertEqual(self.read_status(), {"tool": "grow", "state": "running", "cursor": {"next_index": 5}})
        self.assertFalse((self.workdir / "events.jsonl").exists())
        # simstep is blocked by the same lock and leaves everything untouched
        cp, status = self.run_sim("--hours", "1")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["blocked"]["kind"], "lock_held")
        self.assertEqual(self.bridge.requests, [])
        self.assertEqual(json.loads((self.workdir / ".lock").read_text(encoding="utf-8")), lock)

    def test_stale_lock_is_taken_over(self):
        self.workdir.mkdir(parents=True, exist_ok=True)
        finished = subprocess.Popen([sys.executable, "-c", "pass"])
        finished.wait(timeout=30)
        dead_pid = finished.pid
        self.assertFalse(pid_alive(dead_pid))
        (self.workdir / ".lock").write_text(json.dumps({"pid": dead_pid, "tool": "old", "run_id": "dead", "started_at": "2026-01-01T00:00:00+08:00"}), encoding="utf-8")
        self.bridge.route("POST", "/build/place", PLACE_OK)
        cp, status = self.run_steps([place_step()])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        events = self.read_events()
        stale = [e for e in events if e["event"] == "lock.stale_taken"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["stale_pid"], dead_pid)
        self.assertIn("lock.acquired", [e["event"] for e in events])
        self.assertFalse((self.workdir / ".lock").exists())

    def test_same_workdir_second_writer_blocked_while_first_runs(self):
        def slow_place(ctx):
            time.sleep(0.8)
            return PLACE_OK

        self.bridge.route("POST", "/build/place", slow_place)
        q1 = self.write_queue([place_step(x=1)])
        args = ["--bridge-url", self.bridge.url, "--workdir", str(self.workdir), "--queue", str(q1), "--json", "--no-fsync"]
        proc = self.popen_tool("cs2_helpers.runsteps", args)
        try:
            self.assertTrue(wait_for(lambda: (self.workdir / ".lock").exists(), timeout=8), "first writer never took the lock")
            q2 = self.write_queue([place_step(x=2)])
            cp, status = self.run_steps(queue=q2, workdir=self.workdir, timeout=20)
            self.assertEqual(cp.returncode, 4, cp.stderr)
            self.assertEqual(status["blocked"]["kind"], "lock_held")
            self.assertEqual(status["persisted"], False)
            out, err = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(json.loads(out)["state"], "done")
        self.assertEqual(self.bridge.calls("POST", "/build/place"), 1)
        self.assertFalse((self.workdir / ".lock").exists())


# --------------------------------------------------------------------------- simstep


class SimStepTests(BridgeCase):
    def _wire_sim(self, *, start=None, state_fn=None, overview_fn=None, cancel_polls_paused=True):
        start = start or {"running": True, "inGameHours": 1, "speed": 4, "startFrame": 1000, "targetFrame": 5000, "dismissPopups": False, "dismissedNow": 0, "forcedPause": None}
        flag = {"cancelled": False, "start_params": []}

        def sim_run(ctx):
            flag["start_params"].append(dict(ctx.params))
            if ctx.params.get("cancel") == "true":
                flag["cancelled"] = True
                return {"cancelled": True, "paused": True}
            return start

        def state(ctx):
            if flag["cancelled"]:
                if cancel_polls_paused:
                    return state_body(True, 1600, None)
                return state_body(False, 1600, None)
            return state_fn(ctx)

        self.bridge.route("POST", "/sim/run", sim_run)
        self.bridge.route("GET", "/state", state)
        if overview_fn is not None:
            self.bridge.route("GET", "/city/overview", overview_fn)
        return flag

    def test_success_summary_and_status(self):
        seq = [state_body(True, 1000, None), state_body(False, 3000, None), state_body(False, 4200, None), state_body(True, 5000, None)]

        def state_fn(ctx):
            return seq[min(ctx.call_index - 1, len(seq) - 1)]

        flag = self._wire_sim(state_fn=state_fn)
        cp, status = self.run_sim("--hours", "2", "--speed", "4", "--poll-s", "0.02", "--timeout-s", "5")
        self.assertEqual(cp.returncode, 0, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["schema"], "cs2-helpers/status-v1")
        self.assertEqual(status["tool"], "simstep")
        self.assertEqual(status["state"], "done")
        self.assertIsNone(status["blocked"])
        self.assertEqual(status["counts"]["complete"], 1)
        last = status["last_result"]
        self.assertEqual(last["outcome"], "complete")
        self.assertEqual(last["detail"], "paused_at_target")
        self.assertEqual(last["sim"]["start_frame"], 1000)
        self.assertEqual(last["sim"]["target_frame"], 5000)
        self.assertEqual(last["sim"]["end_frame"], 5000)
        self.assertEqual(last["sim"]["reason"], "paused_at_target")
        self.assertEqual(last["money_before"], 1454009)
        self.assertEqual(last["money_after"], 1454009)
        summary = status["tool_specific"]["summary"]
        self.assertEqual(summary["population"], 11321)
        self.assertEqual(summary["money"], 1454009)
        self.assertEqual(summary["averageHappiness"], 76.5)
        self.assertEqual(summary["unemploymentRate"], 9.5)
        self.assertEqual(summary["demand"]["residential"], {"low": 100, "medium": 40, "high": 0})
        self.assertEqual(summary["demand"]["commercial"], 55)
        self.assertEqual(summary["demand"]["industrial"], 12)
        self.assertEqual(summary["demand"]["office"], 7)
        self.assertEqual(summary["water"]["freshCapacity"], 107000)
        self.assertEqual(summary["water"]["freshConsumption"], 63868)
        self.assertEqual(summary["electricity"]["production"], 425117)
        self.assertEqual(summary["budget"]["balance"], 256572)
        self.assertEqual(summary["alerts"]["countsByType"], {"WaterNotEnough": 2, "RoadDeadEnd": 1})
        self.assertEqual(status["job"]["state"], "done")
        self.assertEqual(status["job"]["end_frame"], 5000)
        posts = self.bridge.requests_for("/sim/run", "POST")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["params"], {"hours": "2.0", "speed": "4.0"})
        self.assertFalse(flag["cancelled"])
        self.assertFalse((self.workdir / ".lock").exists())
        # read-only summary endpoints were GETs
        for path in ("/city/overview", "/city/labor", "/city/demand", "/city/services", "/city/budget", "/city/notifications"):
            self.assertTrue(self.bridge.requests_for(path, "GET"), path)

    def test_human_output_via_sim_wrapper(self):
        seq = [state_body(True, 1000, None), state_body(True, 5000, None)]

        def state_fn(ctx):
            return seq[min(ctx.call_index - 1, len(seq) - 1)]

        self._wire_sim(state_fn=state_fn)
        cp, _ = self.run_sim("--hours", "2", "--speed", "3", "--poll-s", "0.02", "--timeout-s", "5", json_out=False, script="sim.py", prog="wrapper")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("done", cp.stdout)
        self.assertIn("POP 11321", cp.stdout)
        self.assertIn("MONEY 1454009", cp.stdout)
        self.assertIn("DEMAND res(l/m/h)=100/40/0  com=55  ind=12  off=7", cp.stdout)
        self.assertIn("WATER fresh 63868/107000  sewage 63868/100000  POWER 171920/425117", cp.stdout)
        self.assertIn("BUDGET balance 256572 (income 1454009, expenses -1197437)", cp.stdout)
        self.assertIn("ALERTS total=3", cp.stdout)
        start = self.bridge.requests_for("/sim/run", "POST")[0]
        self.assertEqual(start["params"], {"hours": "2.0", "speed": "3.0"})

    def test_low_money_cancels_and_exits_5(self):
        def state_fn(ctx):
            if ctx.call_index == 1:
                return state_body(True, 1000, None)
            return state_body(False, 1500, None)

        def overview(ctx):
            if ctx.call_index == 1:
                return dict(OVERVIEW_RICH, money=900000)
            return dict(OVERVIEW_RICH, money=100000)

        flag = self._wire_sim(state_fn=state_fn, overview_fn=overview)
        cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "10")
        self.assertEqual(cp.returncode, 5, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "paused_for_reserve")
        self.assertIsNone(status["blocked"])
        self.assertEqual(status["last_result"]["outcome"], "failed")
        self.assertEqual(status["last_result"]["detail"], "cash_floor")
        self.assertEqual(status["last_result"]["sim"]["reason"], "cash_floor")
        self.assertEqual(status["last_result"]["sim"]["money_before"], 900000)
        self.assertEqual(status["last_result"]["sim"]["money_after"], 100000)
        self.assertTrue(flag["cancelled"])
        posts = self.bridge.requests_for("/sim/run", "POST")
        self.assertEqual([p["params"] for p in posts], [{"hours": "1.0", "speed": "4.0"}, {"cancel": "true"}])
        self.assertEqual(status["job"]["state"], "cash_floor")
        self.assertTrue(status["job"]["cancel_ok"])
        self.assertIs(status["cash"]["floor_ok"], False)
        self.assertIsNone(status["tool_specific"]["summary"])  # no --snapshot on abort
        self.assertIn("cash.pause", self.event_names())
        self.assertIn("sim.end", self.event_names())

    def test_cash_floor_zero_disables_abort(self):
        seq = [state_body(True, 1000, None), state_body(False, 1500, None), state_body(True, 5000, None)]

        def state_fn(ctx):
            return seq[min(ctx.call_index - 1, len(seq) - 1)]

        flag = self._wire_sim(state_fn=state_fn, overview_fn=lambda ctx: dict(OVERVIEW_RICH, money=100000))
        cp, status = self.run_sim("--hours", "1", "--reserve", "250000", "--cash-floor", "0", "--poll-s", "0.02", "--timeout-s", "5")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(status["last_result"]["detail"], "paused_at_target")
        self.assertFalse(flag["cancelled"])

    def test_timeout_cancels_and_exits_4(self):
        def state_fn(ctx):
            if ctx.call_index == 1:
                return state_body(True, 1000, None)
            return state_body(False, 1100, None)

        flag = self._wire_sim(state_fn=state_fn)
        cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "0.15")
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "sim_timeout")
        self.assertEqual(status["last_result"]["sim"]["reason"], "sim_timeout")
        self.assertTrue(flag["cancelled"])
        posts = self.bridge.requests_for("/sim/run", "POST")
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[1]["params"], {"cancel": "true"})
        self.assertTrue(status["job"]["cancel_ok"])
        self.assertIsNone(status["tool_specific"]["summary"])
        self.assertIn("blocked", self.event_names())

    def test_popup_blocks_exit_4_without_dismissing(self):
        def state_fn(ctx):
            if ctx.call_index == 1:
                return state_body(True, 1000, None)
            return state_body(False, 1200, "popup")

        flag = self._wire_sim(state_fn=state_fn)
        cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "5")
        self.assertEqual(cp.returncode, 4, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "popup")
        self.assertEqual(status["last_result"]["sim"]["reason"], "popup")
        self.assertTrue(flag["cancelled"])
        self.assertEqual(self.bridge.calls("POST", "/ui/popups/dismiss"), 0)
        self.assertEqual(self.bridge.calls("POST", "/ui/popups/set"), 0)
        self.assertEqual(self.bridge.calls("POST", "/sim/control"), 0)
        self.assertNotIn("dismissPopups", self.bridge.requests_for("/sim/run", "POST")[0]["params"])
        self.assertEqual(status["job"]["state"], "popup")

    def test_dismiss_popups_flag_forwarded_late_popup_still_blocks(self):
        def state_fn(ctx):
            if ctx.call_index == 1:
                return state_body(True, 1000, None)
            return state_body(False, 1200, "popup")

        flag = self._wire_sim(state_fn=state_fn)
        cp, status = self.run_sim("--hours", "1", "--dismiss-popups", "--poll-s", "0.02", "--timeout-s", "5")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["blocked"]["kind"], "popup")
        start = self.bridge.requests_for("/sim/run", "POST")[0]
        self.assertEqual(start["params"], {"hours": "1.0", "speed": "4.0", "dismissPopups": "true"})
        self.assertEqual(self.bridge.calls("POST", "/ui/popups/dismiss"), 0)
        self.assertTrue(flag["cancelled"])

    def test_start_response_popup_blocks(self):
        start = {"running": True, "inGameHours": 1, "speed": 4, "startFrame": 1000, "targetFrame": 5000, "dismissPopups": False, "dismissedNow": 0, "forcedPause": "popup"}
        flag = self._wire_sim(start=start, state_fn=lambda ctx: state_body(True, 1000, None) if ctx.call_index == 1 else state_body(False, 1000, "popup"))
        cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "5")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["blocked"]["kind"], "popup")
        self.assertTrue(flag["cancelled"])

    def test_503_on_start_is_outcome_uncertain(self):
        self.bridge.route("POST", "/sim/run", (503, {"error": STUCK_503}))
        cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "2")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(status["state"], "blocked")
        self.assertEqual(status["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(status["last_result"]["outcome"], "unverified")
        self.assertEqual(status["counts"]["unverified"], 1)
        self.assertEqual(self.bridge.calls("POST", "/sim/run"), 1)
        self.assertEqual(self.bridge.calls("POST", "/ui/popups/dismiss"), 0)
        self.assertEqual(status["bridge"]["mod"], "CS2MCP")

    def test_stop_file_cancels_and_exits_7(self):
        wd = self.workdir

        def state_fn(ctx):
            if ctx.call_index == 1:
                return state_body(True, 1000, None)
            if ctx.call_index == 2:
                (wd / "STOP").write_text("stop\n", encoding="utf-8")
            return state_body(False, 1300, None)

        flag = self._wire_sim(state_fn=state_fn)
        cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "10")
        self.assertEqual(cp.returncode, 7, f"stdout={cp.stdout} stderr={cp.stderr}")
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["last_result"]["sim"]["reason"], "stop_requested")
        self.assertTrue(flag["cancelled"])
        self.assertEqual(self.bridge.requests_for("/sim/run", "POST")[1]["params"], {"cancel": "true"})
        self.assertIn("stop.requested", self.event_names())
        self.assertIn("run.cancel", self.event_names())

    def test_snapshot_on_abort_reads_summary(self):
        def state_fn(ctx):
            if ctx.call_index == 1:
                return state_body(True, 1000, None)
            return state_body(False, 1100, None)

        self._wire_sim(state_fn=state_fn)
        cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "0.12", "--snapshot")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        summary = status["tool_specific"]["summary"]
        self.assertIsInstance(summary, dict)
        self.assertEqual(summary["population"], 11321)
        self.assertEqual(summary["budget"]["balance"], 256572)

    def test_invalid_args_exit_2_zero_requests(self):
        base = ["--workdir", str(self.workdir), "--json"]
        for extra in (
            ["--hours", "0.05"],
            ["--hours", "200"],
            ["--hours", "1", "--speed", "9"],
            ["--hours", "1", "--speed", "0.1"],
            ["--hours", "1", "--poll-s", "0"],
            ["--hours", "1", "--timeout-s", "0"],
            ["--hours", "1", "--cash-floor", "-1"],
            ["--hours", "1", "--reserve", "-5"],
            [],
        ):
            self.bridge.clear_requests()
            cp = self.run_tool("cs2_helpers.simstep", base + extra)
            self.assertEqual(cp.returncode, 2, f"{extra}: {cp.stderr}")
            self.assertEqual(self.bridge.requests, [], f"{extra}")
        # --help exits 0
        cp = self.run_tool("cs2_helpers.simstep", ["--help"], bridge_url=False)
        self.assertEqual(cp.returncode, 0)
        self.assertIn("--hours", cp.stdout)
        self.assertIn("--cash-floor", cp.stdout)

    def test_preflight_failure_exit_3(self):
        self.bridge.route("GET", "/state", state_body(city=False))
        cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "1")
        self.assertEqual(cp.returncode, 3, cp.stderr)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(self.bridge.posts(), [])
        self.assertFalse((self.workdir / ".lock").exists())

    def test_concurrent_second_simstep_blocked_by_lock(self):
        def state_fn(ctx):
            if ctx.call_index == 1:
                return state_body(True, 1000, None)
            return state_body(False, 1100, None)

        self._wire_sim(state_fn=state_fn)
        args = ["--bridge-url", self.bridge.url, "--workdir", str(self.workdir), "--hours", "1", "--poll-s", "0.05", "--timeout-s", "0.6", "--json", "--no-fsync"]
        proc = self.popen_tool("cs2_helpers.simstep", args)
        try:
            self.assertTrue(wait_for(lambda: (self.workdir / ".lock").exists(), timeout=8), "simstep never took the lock")
            cp, status = self.run_sim("--hours", "1", "--poll-s", "0.02", "--timeout-s", "1", workdir=self.workdir)
            self.assertEqual(cp.returncode, 4, cp.stderr)
            self.assertEqual(status["blocked"]["kind"], "lock_held")
            out, err = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        self.assertEqual(proc.returncode, 4, f"out={out} err={err}")  # first simstep itself timed out -> blocked sim_timeout exit 4
        first = json.loads(out)
        self.assertEqual(first["blocked"]["kind"], "sim_timeout")
        self.assertEqual(json.loads((self.workdir / "status.json").read_text(encoding="utf-8"))["blocked"]["kind"], "sim_timeout")
        self.assertFalse((self.workdir / ".lock").exists())


# --------------------------------------------------------------------------- misc imports


class ModuleSurfaceTests(unittest.TestCase):
    def test_top_level_helpers_and_shims_import(self):
        parent = str(HELPERS.parent)
        if parent not in sys.path:
            sys.path.insert(0, parent)
        import helpers
        import helpers.cs2 as top_cs2
        import helpers.runsteps as top_runsteps
        import helpers.sim as top_sim

        self.assertTrue(helpers.__version__)
        self.assertEqual(top_cs2.normalize_bridge_url("http://localhost:8642/"), "http://localhost:8642")
        self.assertTrue(callable(top_runsteps.main))
        self.assertTrue(callable(top_sim.run_cli))
        import cs2_helpers

        self.assertEqual(cs2_helpers.EXIT_NAMES[4], "BLOCKED")
        self.assertTrue(hasattr(cs2_helpers, "__version__"))

    def test_step_schema_normalization_details(self):
        steps = rs.normalize_steps(
            [
                {"action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 3, "z2": 4}},
                {"action": "tile.buy", "params": {"tiles": ["1:1", "2:2", "1:1"]}},
            ]
        )
        self.assertEqual(steps[0]["id"], "s0000")
        self.assertEqual(steps[1]["id"], "s0001")
        self.assertEqual(steps[0]["action"], "road.connect")
        self.assertNotIn("snap", steps[0]["params"])  # bridge default (8) applies when omitted
        self.assertEqual(steps[0]["params"]["z2"], 4)
        self.assertEqual(steps[1]["params"]["tiles"], ["1:1", "2:2"])  # duplicates removed, order kept
        self.assertTrue(steps[0]["split_on_fail"])
        self.assertFalse(steps[0]["critical"])
        self.assertEqual(steps[1]["exec"], {})

    def test_simstep_parser_help_does_not_raise(self):
        parser = sim_parser()
        self.assertIn("--hours", parser.format_help())


if __name__ == "__main__":
    unittest.main(verbosity=2)
