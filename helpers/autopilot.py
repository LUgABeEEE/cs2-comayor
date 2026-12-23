#!/usr/bin/env python3
"""Executable alias: ``python helpers/autopilot.py`` == ``python -m cs2_helpers.autopilot``.

Single-process autopilot alternating grow rounds with an external build queue.
DRY-RUN BY DEFAULT; only ``--apply`` executes writes.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cs2_helpers.autopilot import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
