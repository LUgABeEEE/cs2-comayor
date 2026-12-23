"""Small shared helpers for the CLI entry points (argument defaults, output, stdio)."""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import EXIT_BLOCKED, EXIT_USAGE
from .bridge import DEFAULT_BRIDGE_URL, BRIDGE_URL_ENV, normalize_bridge_url
from .store import STATUS_SCHEMA, now_iso


def setup_stdio() -> None:
    """Make stdout/stderr UTF-8 tolerant so non-ASCII names never crash a CLI on Windows."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def resolve_bridge_url(arg: str | None) -> str:
    """--bridge-url > env CS2_BRIDGE_URL > DEFAULT_BRIDGE_URL, validated to loopback http."""
    raw = arg or os.environ.get(BRIDGE_URL_ENV) or DEFAULT_BRIDGE_URL
    return normalize_bridge_url(raw)


def add_bridge_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--bridge-url",
        default=None,
        metavar="URL",
        help=f"Bridge base URL; only http://127.0.0.1:<port> or http://localhost:<port> (default: ${BRIDGE_URL_ENV} or {DEFAULT_BRIDGE_URL})",
    )
    parser.add_argument(
        "--workdir",
        default=None,
        metavar="DIR",
        help="State directory for status.json / events.jsonl / run.log / queue.pos (or env CS2_HELPER_WORKDIR)",
    )
    parser.add_argument("--json", action="store_true", help="Print only the final status JSON (same shape as status.json) to stdout")


def print_json(obj) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    try:
        sys.stdout.write(text + "\n")
    except UnicodeEncodeError:
        sys.stdout.write(json.dumps(obj, ensure_ascii=True, indent=2) + "\n")
    sys.stdout.flush()


def print_error(tool: str, message: str) -> None:
    try:
        print(f"{tool}: error: {message}", file=sys.stderr, flush=True)
    except Exception:
        pass


def lock_held_status(tool: str, info: dict) -> dict:
    """Ephemeral status printed on stdout when the workdir lock is held.

    The real status.json belongs to the lock owner and is never touched here.
    """
    now = now_iso()
    return {
        "schema": STATUS_SCHEMA,
        "tool": tool,
        "run_id": None,
        "state": "blocked",
        "message": (
            f"workdir is locked by pid {info.get('pid')} ({info.get('tool')}); "
            "one writer per workdir - wait for it to finish or use another --workdir"
        ),
        "pid": os.getpid(),
        "started_at": now,
        "updated_at": now,
        "finished_at": now,
        "bridge": {"url": None, "mod": None, "mod_version": None},
        "queue": None,
        "params": {},
        "cursor": {"next_index": None, "in_flight_index": None, "in_flight_step_id": None, "parent_split_of": None},
        "counts": {"complete": 0, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0},
        "cash": {"money": None, "reserve": None, "floor_ok": None, "checked_at": None},
        "blocked": {"kind": "lock_held", "since": now, "detail": f"pid={info.get('pid')} tool={info.get('tool')} run_id={info.get('run_id')}"},
        "last_result": None,
        "job": None,
        "tool_specific": {},
        "persisted": False,
    }


__all__ = [
    "EXIT_BLOCKED",
    "EXIT_USAGE",
    "setup_stdio",
    "resolve_bridge_url",
    "add_bridge_args",
    "print_json",
    "print_error",
    "lock_held_status",
]
