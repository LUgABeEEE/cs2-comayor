"""Alias module: ``gridplan`` is the documentation name for :mod:`cs2_helpers.district`.

It shares the exact same implementation, CLI flags and plan/step formats; only the
program name printed in usage/help differs.
"""

from __future__ import annotations

import sys

from . import district as _district

TOOL = "gridplan"
PLAN_SCHEMA = _district.PLAN_SCHEMA
build_grid_steps = _district.build_grid_roads
build_grid_roads = _district.build_grid_roads
assign_zone_types = _district.assign_zone_types
build_zone_steps = _district.build_zone_steps
road_coverage = _district.road_coverage
filter_existing_road_steps = _district.filter_existing_road_steps
validate_road = _district.validate_road
plan_district = _district.plan_district
DistrictError = _district.DistrictError


def build_parser(prog: str = "gridplan"):
    return _district.build_parser(prog)


def run_cli(argv=None, *, prog: str = "gridplan") -> int:
    return _district.run_cli(argv, prog=prog)


def main(argv=None) -> int:
    _district.setup_stdio()
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
