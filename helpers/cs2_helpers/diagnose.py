"""Alias module: ``diagnose`` is the documentation name for :mod:`cs2_helpers.doctor`.

Same implementation, report schema (``cs2-helpers/diagnose-v1``) and flags; only the
program name printed in usage/help differs.
"""

from __future__ import annotations

import sys

from . import doctor as _doctor

TOOL = _doctor.TOOL
REPORT_SCHEMA = _doctor.REPORT_SCHEMA
DoctorOptions = _doctor.DoctorOptions
ReadOnlyClient = _doctor.ReadOnlyClient
RecordingClient = _doctor.RecordingClient
PreflightError = _doctor.PreflightError
diagnose = _doctor.diagnose
classify_alert = _doctor.classify_alert
strict_paused_reasons = _doctor.strict_paused_reasons
probe_diagnostics = _doctor.probe_diagnostics
render_text = _doctor.render_text
build_parser = _doctor.build_parser


def run_cli(argv=None, *, prog: str = "diagnose") -> int:
    return _doctor.run_cli(argv, prog=prog)


def main(argv=None) -> int:
    _doctor.setup_stdio()
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
