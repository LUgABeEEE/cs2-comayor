"""cs2_helpers - pure standard-library helper layer for the CS2MCP HTTP bridge.

Talking to the bridge is done only through :mod:`cs2_helpers.bridge`.
Nothing in this package edits save files, game memory or process state directly;
every game-state change is an HTTP request to the local bridge.
"""

__version__ = "0.1.0"

# Exit codes shared by every CLI (see docs/BENCHMARK-UPGRADE.md section 5.2).
EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_USAGE = 2
EXIT_PREFLIGHT = 3
EXIT_BLOCKED = 4
EXIT_RESERVE = 5
EXIT_FAILED = 6
EXIT_CANCELLED = 7

EXIT_NAMES = {
    EXIT_OK: "OK",
    EXIT_INTERNAL: "INTERNAL",
    EXIT_USAGE: "USAGE",
    EXIT_PREFLIGHT: "PREFLIGHT",
    EXIT_BLOCKED: "BLOCKED",
    EXIT_RESERVE: "RESERVE",
    EXIT_FAILED: "FAILED",
    EXIT_CANCELLED: "CANCELLED",
}

__all__ = [
    "__version__",
    "EXIT_OK",
    "EXIT_INTERNAL",
    "EXIT_USAGE",
    "EXIT_PREFLIGHT",
    "EXIT_BLOCKED",
    "EXIT_RESERVE",
    "EXIT_FAILED",
    "EXIT_CANCELLED",
    "EXIT_NAMES",
]
