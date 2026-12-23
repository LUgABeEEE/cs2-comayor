#!/usr/bin/env python3
"""Executable alias: ``python helpers/runsteps.py`` == ``python -m cs2_helpers.runsteps``.

The implementation lives in :mod:`cs2_helpers.runsteps` (importable package under
``helpers/``); this thin wrapper only fixes sys.path for direct script execution.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cs2_helpers.runsteps import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
