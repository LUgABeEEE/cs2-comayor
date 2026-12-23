#!/usr/bin/env python3
"""Executable alias: ``python helpers/district.py`` == ``python -m cs2_helpers.district``.

Offline district grid planner: emits a runsteps-compatible steps JSON (and optional
zone.rect steps). Never sends a POST.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cs2_helpers.district import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
