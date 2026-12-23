"""Work directory plumbing shared by the write CLIs: atomic files, event log, status
schema, single-writer lock, STOP file and signal handling. Standard library only."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

STATUS_SCHEMA = "cs2-helpers/status-v1"

WORKDIR_ENV = "CS2_HELPER_WORKDIR"
STOP_FILE_NAME = "STOP"
LOCK_FILE_NAME = ".lock"

STATUS_STATES = (
    "starting",
    "running",
    "waiting_busy",
    "paused_for_reserve",
    "blocked",
    "done",
    "failed",
    "cancelled",
)
COUNT_KEYS = ("complete", "exists", "skipped", "failed", "unverified")
OUTCOMES = ("pending", "running", "complete", "exists", "skipped", "split", "failed", "unverified", "cancelled")
BLOCKED_KINDS = ("tool_busy", "outcome_uncertain", "lock_held", "popup", "sim_timeout", "read_failure")


# --------------------------------------------------------------------------- time / ids


def now_iso() -> str:
    """Local time with UTC offset, second precision, ISO-8601."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_run_id() -> str:
    """``YYYYMMDDTHHMMSS-<4 hex>``."""
    return datetime.now().strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:4]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- files


def resolve_workdir(arg: str | None, *, env_var: str = WORKDIR_ENV, create: bool = True) -> Path:
    """Resolve --workdir > environment > error. Creates the directory when asked."""
    if arg is None or str(arg).strip() == "":
        env_value = os.environ.get(env_var)
        if env_value and env_value.strip():
            arg = env_value.strip()
        else:
            raise ValueError(f"--workdir DIR is required (or set {env_var}); use a short local path such as C:\\cs2-run\\<name>")
    path = Path(os.path.abspath(os.path.expanduser(str(arg))))
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_write_text(path, text: str, *, fsync: bool = True) -> None:
    """Write ``text`` (UTF-8) to ``<path>.tmp`` then os.replace onto ``path``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    data = text.encode("utf-8")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(path, obj, *, fsync: bool = True, indent=None) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=indent) + "\n"
    atomic_write_text(path, text, fsync=fsync)


def read_json(path, default=None):
    """Read a JSON file; return ``default`` when it does not exist. Raises ValueError on bad JSON."""
    path = Path(path)
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON ({exc})") from exc


# --------------------------------------------------------------------------- status


def new_cursor(next_index: int = 0) -> dict:
    return {
        "next_index": int(next_index),
        "in_flight_index": None,
        "in_flight_step_id": None,
        "parent_split_of": None,
    }


def new_counts() -> dict:
    return {key: 0 for key in COUNT_KEYS}


def new_status(tool: str, run_id: str, *, params=None, queue=None, bridge=None, cursor_index: int = 0) -> dict:
    """Status envelope shared by every write tool (schema ``cs2-helpers/status-v1``)."""
    now = now_iso()
    return {
        "schema": STATUS_SCHEMA,
        "tool": tool,
        "run_id": run_id,
        "state": "starting",
        "message": "",
        "pid": os.getpid(),
        "started_at": now,
        "updated_at": now,
        "finished_at": None,
        "bridge": bridge if bridge is not None else {"url": None, "mod": None, "mod_version": None},
        "queue": queue,
        "params": params if params is not None else {},
        "cursor": new_cursor(cursor_index),
        "counts": new_counts(),
        "cash": {"money": None, "reserve": None, "floor_ok": None, "checked_at": None},
        "blocked": None,
        "last_result": None,
        "job": None,
        "tool_specific": {},
    }


# --------------------------------------------------------------------------- events / log


class EventLog:
    """Append-only ``events.jsonl`` (one JSON object per line, flushed and fsynced) plus a
    human ``run.log``. Every record carries ts/run_id/tool/event. Echoed to stderr."""

    def __init__(self, workdir, *, run_id: str, tool: str, fsync: bool = True, echo: bool = True):
        self.workdir = Path(workdir)
        self.run_id = run_id
        self.tool = tool
        self.fsync = fsync
        self.echo = echo
        self.events_path = self.workdir / "events.jsonl"
        self.log_path = self.workdir / "run.log"
        self._events = open(self.events_path, "a", encoding="utf-8", newline="\n")
        self._log = open(self.log_path, "a", encoding="utf-8", newline="\n")

    def _write_log(self, text: str) -> None:
        self._log.write(text + "\n")
        self._log.flush()
        if self.fsync:
            try:
                os.fsync(self._log.fileno())
            except OSError:
                pass

    def log(self, message: str, *, level: str | None = None) -> str:
        """Write one ``HH:MM:SS <message>`` line to run.log (and stderr when echo is on)."""
        clean = str(message).replace("\r", " ").replace("\n", " ")
        prefix = time.strftime("%H:%M:%S")
        line = f"{prefix} {clean}"
        self._write_log(line)
        if self.echo:
            try:
                print(line, file=sys.stderr, flush=True)
            except Exception:
                pass
        return line

    def emit(self, event: str, **fields) -> dict:
        rec = {"ts": now_iso(), "run_id": self.run_id, "tool": self.tool, "event": event}
        for key, value in fields.items():
            if value is None:
                continue
            rec[key] = value
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"), default=str)
        self._events.write(line + "\n")
        self._events.flush()
        if self.fsync:
            try:
                os.fsync(self._events.fileno())
            except OSError:
                pass
        message = fields.get("message") or fields.get("detail") or ""
        level = fields.get("level")
        tag = f"[{event}{':' + level + ']' if level else ']'}"
        suffix = ""
        if fields.get("index") is not None or fields.get("step_id"):
            suffix = f" (index={fields.get('index')} id={fields.get('step_id')})"
        self.log(f"{tag}{suffix} {message}".rstrip())
        return rec

    def close(self) -> None:
        for fh in (self._events, self._log):
            try:
                fh.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- lock


class LockHeld(Exception):
    """Another live process owns ``<workdir>/.lock``."""

    def __init__(self, info):
        self.info = info if isinstance(info, dict) else {}
        pid = self.info.get("pid")
        tool = self.info.get("tool")
        super().__init__(f"workdir is locked by pid {pid} ({tool}); one writer per workdir")


def pid_alive(pid) -> bool:
    """Best-effort liveness check that never signals or terminates the target process."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k32.GetExitCodeProcess.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return ctypes.get_last_error() == 5  # access denied => exists
            try:
                code = wintypes.DWORD()
                if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == STILL_ACTIVE
            finally:
                k32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class RunLock:
    """Single-writer lock: ``<workdir>/.lock`` created with O_CREAT|O_EXCL.

    A lock whose PID is no longer alive is stale and is taken over (reported in
    ``stale_taken``). Release only removes the lock file if it is still ours.
    """

    def __init__(self, workdir, *, tool: str, run_id: str):
        self.workdir = Path(workdir)
        self.tool = tool
        self.run_id = run_id
        self.path = self.workdir / LOCK_FILE_NAME
        self._held = False
        self.stale_taken = None

    def _read_info(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def acquire(self) -> "RunLock":
        payload = json.dumps(
            {
                "pid": os.getpid(),
                "tool": self.tool,
                "run_id": self.run_id,
                "started_at": now_iso(),
            }
        ).encode("utf-8")
        for _ in range(8):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                info = self._read_info()
                pid = info.get("pid")
                if isinstance(pid, int) and not isinstance(pid, bool) and pid_alive(pid):
                    raise LockHeld(info)
                # Stale lock: remember it, remove it and race again with O_EXCL.
                self.stale_taken = info or {"pid": None}
                try:
                    os.unlink(self.path)
                except FileNotFoundError:
                    pass
                except OSError:
                    time.sleep(0.05)
                continue
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            self._held = True
            return self
        raise LockHeld(self._read_info())

    def release(self) -> None:
        if not self._held:
            return
        self._held = False
        try:
            info = self._read_info()
            if info.get("pid") == os.getpid() and info.get("run_id") == self.run_id:
                os.unlink(self.path)
        except FileNotFoundError:
            pass
        except OSError:
            pass

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


# --------------------------------------------------------------------------- STOP / signals


def stop_path(workdir) -> Path:
    return Path(workdir) / STOP_FILE_NAME


class StopController:
    """Cooperative cancellation: ``<workdir>/STOP`` file or SIGINT/SIGTERM/SIGBREAK.

    Signal handlers only set a flag. A write request that is already in flight is always
    allowed to finish (up to the HTTP timeout); the flag is acted on between steps, during
    poll gaps and during sleeps.
    """

    def __init__(self, workdir):
        self.workdir = Path(workdir)
        self.signum = None
        self._installed = False
        self._prev = {}
        names = ["SIGINT", "SIGTERM"]
        if hasattr(signal, "SIGBREAK"):
            names.append("SIGBREAK")
        if hasattr(signal, "SIGHUP"):
            names.append("SIGHUP")
        self._signal_names = names

    def install(self) -> "StopController":
        if self._installed:
            return self
        for name in self._signal_names:
            sig = getattr(signal, name, None)
            if sig is None:
                continue
            try:
                self._prev[sig] = signal.getsignal(sig)
                signal.signal(sig, self._handler)
            except (ValueError, OSError, RuntimeError):
                # Not on the main thread or signal unsupported: STOP file still works.
                pass
        self._installed = True
        return self

    def _handler(self, signum, frame):  # noqa: ARG002 - signal handler signature
        if self.signum is None:
            self.signum = signum

    def restore(self) -> None:
        if not self._installed:
            return
        self._installed = False
        for sig, prev in self._prev.items():
            try:
                signal.signal(sig, prev)
            except (ValueError, OSError, RuntimeError, TypeError):
                pass
        self._prev = {}

    def signal_name(self):
        if self.signum is None:
            return None
        try:
            return signal.Signals(self.signum).name
        except Exception:
            return f"SIG{self.signum}"

    def requested(self) -> bool:
        if self.signum is not None:
            return True
        try:
            return stop_path(self.workdir).exists()
        except OSError:
            return False

    def source(self):
        """Human description of why stop was requested, or None."""
        if self.signum is not None:
            return f"signal:{self.signal_name()}"
        try:
            if stop_path(self.workdir).exists():
                return f"file:{STOP_FILE_NAME}"
        except OSError:
            pass
        return None

    def sleep(self, seconds: float, *, tick: float = 0.1) -> bool:
        """Sleep up to ``seconds`` in small slices. Returns True as soon as stop is requested."""
        if seconds is None or seconds <= 0:
            return self.requested()
        end = time.monotonic() + float(seconds)
        tick = max(0.005, min(float(tick), float(seconds)))
        while True:
            if self.requested():
                return True
            remaining = end - time.monotonic()
            if remaining <= 0:
                return self.requested()
            time.sleep(min(tick, remaining))

    def __enter__(self):
        return self.install()

    def __exit__(self, exc_type, exc, tb):
        self.restore()
        return False


__all__ = [
    "STATUS_SCHEMA",
    "WORKDIR_ENV",
    "STOP_FILE_NAME",
    "LOCK_FILE_NAME",
    "STATUS_STATES",
    "COUNT_KEYS",
    "OUTCOMES",
    "BLOCKED_KINDS",
    "now_iso",
    "new_run_id",
    "sha256_bytes",
    "sha256_file",
    "resolve_workdir",
    "atomic_write_text",
    "atomic_write_json",
    "read_json",
    "new_cursor",
    "new_counts",
    "new_status",
    "EventLog",
    "LockHeld",
    "pid_alive",
    "RunLock",
    "stop_path",
    "StopController",
]
