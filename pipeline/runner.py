"""Generic async extraction runner shared by all D-Tools SI objects.

Flow for every object:
    1. Fetch ALL masterlist pages (before marking anything, so pages don't shift).
    2. Save data/<name>/masterlist.json.
    3. Concurrently, per item: get details -> save data/<name>/ids/<file>.json -> mark as imported.
       An item is only marked after its JSON was saved.
    4. Save a run summary to data/<name>/_runs/run_<stamp>.json.

Each object subclasses Extractor and fills in the object-specific parts.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import Any

from .common import (
    DEFAULT_DATA_DIR, describe_error, fetch_masterlist, find_first, get_api_key, run_stamp,
    safe_filename, setup_logging, utc_now_iso, write_json, write_json_async,
)

log = logging.getLogger("dtools_extract")

ItemKey = tuple  # identifies one item, e.g. (id,) or (project_id, co_number)


class Extractor:
    # ---- override in subclasses -------------------------------------------------
    name: str = ""                 # output folder under data/, e.g. "timesheets"
    title: str = ""                # human name for help text / logs
    list_keys: list[str] = []      # candidate response fields holding the list
    id_keys: list[str] = ["Id"]    # candidate fields holding an item's id

    def make_client(self, **options):
        raise NotImplementedError

    def list_method(self, client):
        """Bound async list method, e.g. client.get_timesheets."""
        raise NotImplementedError

    async def get_detail(self, client, key: ItemKey, args: argparse.Namespace) -> Any:
        raise NotImplementedError

    async def mark_imported(self, client, key: ItemKey) -> Any:
        raise NotImplementedError

    def add_arguments(self, masterlist: argparse._ArgumentGroup,
                      detail: argparse._ArgumentGroup) -> None:
        """Object-specific CLI options (in addition to the shared ones)."""

    def list_filters(self, args: argparse.Namespace) -> dict:
        """Keyword arguments for the list method (besides paging)."""
        return {
            "include_imported": args.include_imported,
            "include_deleted": args.include_deleted,
            "search_text": args.search_text,
            "clients": args.clients,
        }

    def item_key(self, record: dict) -> ItemKey | None:
        item_id = find_first(record, self.id_keys)
        return None if item_id is None else (str(item_id),)

    def filename(self, key: ItemKey) -> str:
        return "_".join(safe_filename(part) for part in key if part) + ".json"

    def label(self, key: ItemKey) -> str:
        return str(key[0])

    def describe(self, key: ItemKey) -> dict:
        """Fields identifying an item in the run summary."""
        return {"id": key[0]}

    # ---- shared CLI -------------------------------------------------------------
    @property
    def description(self) -> str:
        return f"Extract D-Tools SI {self.title} to JSON (async)."

    def build_parser(self) -> argparse.ArgumentParser:
        return self.configure_parser(argparse.ArgumentParser(description=self.description))

    def configure_parser(self, p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        """Add this object's options (shared + object-specific) to a parser or subparser."""
        g = p.add_argument_group("masterlist settings")
        g.add_argument("--include-imported", action="store_true",
                       help="Include items already marked as imported (API default: false).")
        g.add_argument("--include-deleted", action="store_true",
                       help="Include items deleted in SI (API default: false).")
        g.add_argument("--search-text", help="Free-text search filter.")
        g.add_argument("--client", dest="clients", action="append",
                       help="Filter by client. Repeat for several.")
        g.add_argument("--page-size", type=int, default=50, help="Page size (default 50).")
        g.add_argument("--max-pages", type=int, help="Stop after this many pages (testing).")
        d = p.add_argument_group("detail settings")
        self.add_arguments(g, d)

        r = p.add_argument_group("run control")
        r.add_argument("--masterlist-only", action="store_true",
                       help="Only extract and save the masterlist.")
        r.add_argument("--no-mark-imported", action="store_true",
                       help="Extract details but do NOT mark them as imported.")
        r.add_argument("--skip-existing", action="store_true",
                       help="Skip items whose detail JSON already exists.")
        r.add_argument("--only-id", action="append",
                       help="Only process this id. Repeat for several.")
        r.add_argument("--limit", type=int, help="Process at most N masterlist entries.")
        r.add_argument("--concurrency", type=int, default=5,
                       help="Maximum API requests in flight at once (default 5).")
        r.add_argument("--retries", type=int, default=3,
                       help="Retries per request on network errors / HTTP 429 / 5xx (default 3).")
        r.add_argument("--backoff", type=float, default=1.0,
                       help="Base retry delay in seconds; doubles each retry (default 1.0).")
        r.add_argument("--timeout", type=int, default=60, help="Request timeout in seconds.")
        r.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR,
                       help="Root data folder (default ./data).")
        r.add_argument("-v", "--verbose", action="store_true")
        return p

    # ---- run --------------------------------------------------------------------
    def select_targets(self, items: list[dict], args: argparse.Namespace) -> list[ItemKey]:
        """De-duplicate masterlist entries on their key and apply run filters."""
        seen: set[ItemKey] = set()
        targets: list[ItemKey] = []
        for rec in items:
            key = self.item_key(rec)
            if key is None:
                log.warning("Masterlist entry without an id, skipped: %s", rec)
                continue
            if key in seen or (args.only_id and key[0] not in args.only_id):
                continue
            seen.add(key)
            targets.append(key)
        return targets[: args.limit] if args.limit else targets

    async def process_item(self, client, key: ItemKey, ids_dir: Path,
                           args: argparse.Namespace, summary: dict, progress: "Progress") -> None:
        """get details -> save JSON -> mark as imported, for one item."""
        fname = self.filename(key)
        path = ids_dir / fname
        label = self.label(key)
        entry = {**self.describe(key), "file": fname}

        if args.skip_existing and path.exists():
            summary["skipped"].append(entry)
            log.info("%s %s exists, skipped", progress.tick(), fname)
            return

        try:
            detail = await self.get_detail(client, key, args)
            await write_json_async(path, detail)
            summary["saved"].append(entry)
        except Exception as exc:  # noqa: BLE001 - one item must not stop the run
            summary["failed"].append({**entry, "stage": "detail", "error": describe_error(exc)})
            log.error("%s Failed to extract %s: %s", progress.tick(), label, describe_error(exc))
            return  # not saved -> not marked, so it's picked up next run

        if args.no_mark_imported:
            log.info("%s Saved %s -> %s", progress.tick(), label, fname)
            return

        try:
            await self.mark_imported(client, key)
            summary["marked_imported"].append(entry)
            log.info("%s Saved + marked imported %s -> %s", progress.tick(), label, fname)
        except Exception as exc:  # noqa: BLE001
            summary["failed"].append({**entry, "stage": "mark_imported",
                                      "error": describe_error(exc)})
            log.error("%s Saved %s but failed to mark as imported: %s",
                      progress.tick(), label, describe_error(exc))

    async def run_async(self, args: argparse.Namespace, client=None) -> int:
        out_dir = args.data_dir / self.name
        ids_dir = out_dir / "ids"
        started = utc_now_iso()
        t0 = time.perf_counter()
        summary: dict[str, Any] = {
            "object": self.name,
            "started_at_utc": started,
            "parameters": {k: (str(v) if isinstance(v, Path) else v)
                           for k, v in vars(args).items()},
            "masterlist_count": 0, "saved": [], "skipped": [], "marked_imported": [],
            "failed": [],
        }
        if client is None:
            client = self.make_client(api_key=get_api_key(), timeout=args.timeout,
                                      max_concurrency=args.concurrency,
                                      retries=args.retries, backoff=args.backoff)
        try:
            async with client:
                filters = self.list_filters(args)
                log.info("Extracting %s masterlist...", self.title)
                found_key, items = await fetch_masterlist(
                    self.list_method(client), list_keys=self.list_keys,
                    page_size=args.page_size, max_pages=args.max_pages, **filters)
                summary["masterlist_count"] = len(items)
                await write_json_async(out_dir / "masterlist.json", {
                    "extracted_at_utc": started,
                    "parameters": {**filters, "page_size": args.page_size},
                    "total_count": len(items),
                    found_key or self.list_keys[0]: items,
                })
                log.info("Saved masterlist: %d entries -> %s", len(items),
                         out_dir / "masterlist.json")

                if not args.masterlist_only:
                    targets = self.select_targets(items, args)
                    log.info("Processing %d %s with concurrency %d...",
                             len(targets), self.title, args.concurrency)
                    progress = Progress(len(targets))
                    await asyncio.gather(*(
                        self.process_item(client, key, ids_dir, args, summary, progress)
                        for key in targets
                    ))
        finally:
            # Written even on errors or Ctrl+C, so you can see what got done
            summary["finished_at_utc"] = utc_now_iso()
            summary["elapsed_seconds"] = round(time.perf_counter() - t0, 1)
            write_json(out_dir / "_runs" / f"run_{run_stamp()}.json", summary)

        log.info("Done in %.1fs. saved=%d skipped=%d marked_imported=%d failed=%d",
                 summary["elapsed_seconds"], len(summary["saved"]), len(summary["skipped"]),
                 len(summary["marked_imported"]), len(summary["failed"]))
        return 1 if summary["failed"] else 0

    def run(self, args: argparse.Namespace, client=None) -> int:
        return asyncio.run(self.run_async(args, client=client))

    def execute(self, args: argparse.Namespace) -> int:
        """Validate parsed options, set up logging and run."""
        if args.concurrency < 1:
            raise SystemExit("--concurrency must be at least 1")
        setup_logging(args.verbose)
        return self.run(args)

    def main(self, argv: list[str] | None = None) -> int:
        return self.execute(self.build_parser().parse_args(argv))


class Progress:
    """Counts finished items for '[n/total]' log lines (safe: single event loop)."""

    def __init__(self, total: int) -> None:
        self.total, self.done = total, 0

    def tick(self) -> str:
        self.done += 1
        return f"[{self.done}/{self.total}]"


def cli(extractor: Extractor) -> None:
    sys.exit(extractor.main())
