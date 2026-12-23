#!/usr/bin/env python3
"""Executable alias: ``python helpers/doctor.py`` == ``python -m cs2_helpers.doctor``.

Read-only live-save health check (red/yellow/green table). GET only, no lock, no writes.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cs2_helpers.doctor import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
