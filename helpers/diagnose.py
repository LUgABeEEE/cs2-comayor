#!/usr/bin/env python3
"""Executable alias: ``python helpers/diagnose.py`` == ``python -m cs2_helpers.diagnose``.

``diagnose`` is the name used in docs/DIAGNOSTICS-REQUIREMENTS.md for the same read-only
health check implemented in :mod:`cs2_helpers.doctor`.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cs2_helpers.diagnose import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
