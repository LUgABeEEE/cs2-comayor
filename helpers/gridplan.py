#!/usr/bin/env python3
"""Executable alias: ``python helpers/gridplan.py`` == ``python -m cs2_helpers.gridplan``.

``gridplan`` is the name used in docs/BENCHMARK-UPGRADE.md for the same offline district
grid planner implemented in :mod:`cs2_helpers.district`.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cs2_helpers.gridplan import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
