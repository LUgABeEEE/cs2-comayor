#!/usr/bin/env python3
"""Executable alias: ``python helpers/sim.py --hours H --speed S ...`` ==
``python -m cs2_helpers.simstep ...``.

Advances the simulation for a bounded number of in-game hours through
``POST /sim/run``, polls ``/state`` until the bridge pauses at the target frame, enforces
a cash floor (cancel + exit 5), and prints a compact city summary. Implementation lives
in :mod:`cs2_helpers.simstep`.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cs2_helpers.simstep import run_cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(run_cli(None, prog="sim"))
