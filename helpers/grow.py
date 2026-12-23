#!/usr/bin/env python3
"""Executable alias: ``python helpers/grow.py`` == ``python -m cs2_helpers.grow``.

Diagnostic-driven growth loop. DRY-RUN BY DEFAULT; only ``--apply`` sends writes
(never run ``--apply`` against a live game without a backup save and supervision).
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cs2_helpers.grow import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
