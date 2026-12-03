"""Single entry point for D-Tools SI extractions.

Usage:
    python extract.py <object> [options]
    python extract.py all [options]

Examples:
    python extract.py timesheets --include-imported --no-mark-imported --limit 20 -v
    python extract.py projects --masterlist-only --include-imported --include-deleted
    python extract.py all                                  # every object, new items only
    python extract.py all --include-imported               # full refresh
    python extract.py all --objects timesheets projects    # chosen objects, in that order
    python extract.py -h                 # list objects
    python extract.py <object> -h        # options for one object

Only one run can be active at a time; a second run exits with code 2.
Exit codes: 0 = OK, 1 = something failed (see log), 2 = another run in progress,
130 = interrupted (Ctrl+C).
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from pipeline.common import ROOT_DIR
from pipeline.lock import RunLock, RunLockedError
from pipeline.logs import blank_lines, log_file_path, new_run_id, setup_logging
from pipeline.registry import EXTRACTORS
from pipeline.runner import Extractor, ObjectStats

log = logging.getLogger("dtools_extract")

LOCK_FILE = ROOT_DIR / ".extract.lock"
ALL_ONLY_OPTIONS = ("object", "objects", "skip", "fail_fast")
EXIT_OK, EXIT_FAILED, EXIT_LOCKED, EXIT_INTERRUPTED = 0, 1, 2, 130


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


def plan(args: argparse.Namespace) -> list[tuple[Extractor, argparse.Namespace]]:
    """Objects to run, each with its own full set of options."""
    if args.object != "all":
        return [(EXTRACTORS[args.object], args)]
    shared = {k: v for k, v in vars(args).items() if k not in ALL_ONLY_OPTIONS}
    names = [n for n in (args.objects or EXTRACTORS) if n not in args.skip]
    runs = []
    for name in names:
        extractor = EXTRACTORS[name]
        # Start from this object's own defaults, then apply the shared options given.
        defaults = vars(extractor.build_parser().parse_args([]))
        runs.append((extractor, argparse.Namespace(**{**defaults, **shared})))
    return runs


def run(args: argparse.Namespace, argv: list[str]) -> int:
    runs = plan(args)
    if not runs:
        log.error("RUN END | status=FAILED | no objects left to run")
        return EXIT_FAILED

    log.info("===== RUN START ===== | command: extract.py %s | objects=%s",
             " ".join(argv), ",".join(e.name for e, _ in runs))
    t0 = time.perf_counter()
    results: list[ObjectStats] = []
    interrupted = False
    try:
        for extractor, object_args in runs:
            stats = extractor.run(object_args)
            results.append(stats)
            if stats.status != "OK" and getattr(args, "fail_fast", False):
                log.error("RUN | --fail-fast: not running the remaining objects")
                break
    except KeyboardInterrupt:
        interrupted = True

    not_run = [e.name for e, _ in runs][len(results) + (1 if interrupted else 0):]
    if interrupted:
        status = "INTERRUPTED"
    elif all(s.status == "OK" for s in results) and not not_run:
        status = "OK"
    else:
        status = "FAILED" if any(s.status == "FAILED" for s in results) else "PARTIAL"

    per_object = "; ".join(
        f"{s.name}: {s.status} masterlist={s.masterlist} extracted={s.extracted} "
        f"marked={s.marked} failed={s.failed} skipped={s.skipped}" for s in results)
    log.info("===== RUN END ===== | status=%s | %s%s | %.1fs", status, per_object or "-",
             f" | not run: {','.join(not_run)}" if not_run else "", time.perf_counter() - t0)

    if interrupted:
        return EXIT_INTERRUPTED
    return EXIT_OK if status == "OK" else EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv)
    if args.concurrency < 1:
        raise SystemExit("--concurrency must be at least 1")

    run_id = new_run_id()
    logger = setup_logging(args.log_dir, args.log_max_mb, args.log_retention_days,
                           args.verbose)
    blank_lines(logger)  # space between runs in the log file

    lock = RunLock(LOCK_FILE)
    try:
        lock.acquire(run_id)
    except RunLockedError as holder:
        log.warning("RUN BLOCKED | another run is in progress (%s); this run did not start. "
                    "Command: extract.py %s", holder, " ".join(argv))
        return EXIT_LOCKED

    try:
        log.debug("Log file: %s", log_file_path(logger))
        return run(args, argv)
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
