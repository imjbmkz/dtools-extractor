"""Single entry point for D-Tools SI extractions.

Usage:
    python extract.py <object> [options]
    python extract.py all [options]

Examples:
    python extract.py timesheets --include-imported --no-mark-imported --limit 20 -v
    python extract.py projects --masterlist-only --include-imported --include-deleted
    python extract.py all                                  # every object, new items only
    python extract.py all --objects timesheets projects    # chosen objects, in that order
    python extract.py all --skip projects --no-mark-imported
    python extract.py -h                 # list objects
    python extract.py <object> -h        # options for one object
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from pipeline.common import describe_error, setup_logging
from pipeline.registry import EXTRACTORS
from pipeline.runner import Extractor

log = logging.getLogger("dtools_extract")

ALL_ONLY_OPTIONS = ("object", "objects", "skip", "fail_fast")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract D-Tools SI objects to JSON (async).",
        epilog="Run 'python extract.py <object> -h' for that object's options.",
    )
    sub = parser.add_subparsers(dest="object", required=True, metavar="object",
                                title="objects")
    for name, extractor in EXTRACTORS.items():
        extractor.configure_parser(
            sub.add_parser(name, help=extractor.title, description=extractor.description))

    # "all" accepts the options every object shares; object-specific options
    # (e.g. --project-number) use their defaults.
    all_parser = sub.add_parser(
        "all", help="run every object, one after another",
        description="Run every object one after another with the shared options. "
                    "Object-specific options use their defaults; run an object on its own "
                    "to set them.")
    Extractor().configure_parser(all_parser)
    names = list(EXTRACTORS)
    sel = all_parser.add_argument_group("object selection")
    sel.add_argument("--objects", nargs="+", choices=names, metavar="OBJECT",
                     help=f"Objects to run, in this order (default: all: {' '.join(names)}).")
    sel.add_argument("--skip", action="append", choices=names, default=[], metavar="OBJECT",
                     help="Object to leave out. Repeat for several.")
    sel.add_argument("--fail-fast", action="store_true",
                     help="Stop at the first object that fails (default: carry on).")
    return parser


def run_all(args: argparse.Namespace) -> int:
    setup_logging(args.verbose)
    shared = {k: v for k, v in vars(args).items() if k not in ALL_ONLY_OPTIONS}
    names = [n for n in (args.objects or EXTRACTORS) if n not in args.skip]
    if not names:
        raise SystemExit("No objects left to run.")

    results: list[tuple[str, str, float]] = []
    for name in names:
        extractor = EXTRACTORS[name]
        # Start from this object's own defaults, then apply the shared options given.
        defaults = vars(extractor.build_parser().parse_args([]))
        object_args = argparse.Namespace(**{**defaults, **shared})
        log.info("===== %s =====", name)
        t0 = time.perf_counter()
        try:
            rc = extractor.execute(object_args)
            status = "ok" if rc == 0 else "completed with failed items (see run summary)"
        except KeyboardInterrupt:
            raise
        except BaseException as exc:  # noqa: BLE001 - e.g. masterlist request failed
            log.error("%s stopped: %s", name, describe_error(exc))
            status = f"error: {describe_error(exc)}"
        results.append((name, status, time.perf_counter() - t0))
        if status != "ok" and args.fail_fast:
            log.error("--fail-fast: not running the remaining objects.")
            break

    log.info("===== summary =====")
    for name, status, seconds in results:
        log.info("%-12s %6.1fs  %s", name, seconds, status)
    skipped = [n for n in names if n not in {r[0] for r in results}]
    if skipped:
        log.info("not run: %s", ", ".join(skipped))
    return 0 if all(status == "ok" for _, status, _ in results) and not skipped else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.object == "all":
        return run_all(args)
    return EXTRACTORS[args.object].execute(args)


if __name__ == "__main__":
    sys.exit(main())
