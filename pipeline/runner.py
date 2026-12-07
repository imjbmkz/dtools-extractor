"""Generic async extraction runner shared by all D-Tools SI objects.

Flow for every object:
    1. Fetch ALL masterlist pages (before marking anything, so pages don't shift).
    2. Save data/<name>/masterlist.json.
    3. Concurrently, per item: get details (and site notes, for tasks / service orders)
       -> save data/<name>/ids/<file>.json (and data/<name>/site_notes/<file>.json)
       -> mark as imported.
       If any extraction call fails the item is skipped, nothing is saved for it and it is
       NOT marked; the error is logged.

Logging (see pipeline/logs.py), searchable keywords:
    OBJECT START / OBJECT END   per object, END carries the counts
    MASTERLIST                  masterlist saved
    ITEM OK / ITEM FAILED / ITEM SKIPPED   one line per item
    OBJECT FAILED               the object stopped (e.g. masterlist request failed)

Each object subclasses Extractor and fills in the object-specific parts.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable

from .common import (
    DEFAULT_DATA_DIR, ROOT_DIR, describe_error, fetch_masterlist, find_first, get_api_key,
    safe_filename, write_json_async,
)

log = logging.getLogger("dtools_extract")

ItemKey = tuple  # identifies one item, e.g. (id,) or (project_id, co_number)


@dataclass
class ObjectStats:
    name: str
    masterlist: int = 0
    extracted: int = 0
    marked: int = 0
    extract_failed: int = 0
    mark_failed: int = 0
    skipped: int = 0
    seconds: float = 0.0
    error: str | None = None      # set when the object stopped (e.g. masterlist failed)
    interrupted: bool = False

    @property
    def failed(self) -> int:
        return self.extract_failed + self.mark_failed

    @property
    def status(self) -> str:
        if self.interrupted:
            return "INTERRUPTED"
        if self.error:
            return "FAILED"
        return "PARTIAL" if self.failed else "OK"

    def counts(self) -> str:
        return (f"masterlist={self.masterlist} extracted={self.extracted} marked={self.marked} "
                f"failed={self.failed} (extract={self.extract_failed}, mark={self.mark_failed}) "
                f"skipped={self.skipped}")


class Extractor:
    # ---- override in subclasses -------------------------------------------------
    name: str = ""                 # output folder under data/, e.g. "timesheets"
    title: str = ""                # human name for help text
    list_keys: list[str] = []      # candidate response fields holding the list
    id_keys: list[str] = ["Id"]    # candidate fields holding an item's id
    has_site_notes: bool = False   # True: also fetch Mobile Install site notes per item

    def make_client(self, **options):
        raise NotImplementedError

    def list_method(self, client):
        """Bound async list method, e.g. client.get_timesheets."""
        raise NotImplementedError

    async def get_detail(self, client, key: ItemKey, args: argparse.Namespace) -> Any:
        raise NotImplementedError

    async def mark_imported(self, client, key: ItemKey) -> Any:
        raise NotImplementedError

    async def get_site_notes(self, client, key: ItemKey) -> Any:
        """Only for objects with has_site_notes = True."""
        raise NotImplementedError

    def extraction_calls(self, client, key: ItemKey,
                         args: argparse.Namespace) -> dict[str, Awaitable]:
        """Calls that make up one item's extraction, keyed by output subfolder.
        They run concurrently; the item only counts as extracted if all succeed."""
        calls = {"ids": self.get_detail(client, key, args)}
        if self.has_site_notes and not getattr(args, "no_site_notes", False):
            calls["site_notes"] = self.get_site_notes(client, key)
        return calls

    def add_arguments(self, masterlist: argparse._ArgumentGroup,
                      detail: argparse._ArgumentGroup) -> None:
        """Object-specific CLI options (in addition to the shared ones)."""

    def list_filters(self, args: argparse.Namespace) -> dict:
        """Keyword arguments for the list method (besides paging)."""
        return {
            "include_imported": args.include_imported,
            "include_archived": args.include_archived,
            "include_deleted": args.include_deleted,
            "search_text": args.search_text,
            "clients": args.clients,
        }

    def item_key(self, record: dict) -> ItemKey | None:
        item_id = find_first(record, self.id_keys)
        return None if item_id is None else (str(item_id),)

    def filename(self, key: ItemKey) -> str:
        return "_".join(safe_filename(part) for part in key if part) + ".json"

    def describe(self, key: ItemKey) -> dict:
        """Fields identifying an item in log lines."""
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
        g.add_argument("--include-archived", action="store_true",
                               help="Include items that were already archived (API default: false).")
        g.add_argument("--include-deleted", action="store_true",
                       help="Include items deleted in SI (API default: false).")
        g.add_argument("--search-text", help="Free-text search filter.")
        g.add_argument("--client", dest="clients", action="append",
                       help="Filter by client. Repeat for several.")
        g.add_argument("--page-size", type=int, default=50, help="Page size (default 50).")
        g.add_argument("--max-pages", type=int, help="Stop after this many pages (testing).")
        d = p.add_argument_group("detail settings")
        if self.has_site_notes:
            d.add_argument("--no-site-notes", action="store_true",
                           help="Don't fetch Mobile Install site notes (saved to "
                                f"data/{self.name}/site_notes/ by default).")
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

        lg = p.add_argument_group("logging")
        lg.add_argument("--log-dir", type=Path, default=ROOT_DIR / "logs",
                        help="Log folder (default ./logs).")
        lg.add_argument("--log-max-mb", type=float, default=10,
                        help="Start a new log file once the current one reaches this size "
                             "in MB (default 10). A new file also starts every day.")
        lg.add_argument("--log-retention-days", type=int, default=30,
                        help="Delete log files older than this many days (default 30, 0 = keep all).")
        lg.add_argument("-v", "--verbose", action="store_true",
                        help="Debug logging (paging details, HTTP requests).")
        return p

    # ---- run --------------------------------------------------------------------
    def select_targets(self, items: list[dict], args: argparse.Namespace) -> list[ItemKey]:
        """De-duplicate masterlist entries on their key and apply run filters."""
        seen: set[ItemKey] = set()
        targets: list[ItemKey] = []
        for rec in items:
            key = self.item_key(rec)
            if key is None:
                log.warning("ITEM SKIPPED %s | masterlist entry without an id: %s", self.name, rec)
                continue
            if key in seen or (args.only_id and key[0] not in args.only_id):
                continue
            seen.add(key)
            targets.append(key)
        return targets[: args.limit] if args.limit else targets

    def _ident(self, key: ItemKey) -> str:
        return " ".join(f"{k}={v}" for k, v in self.describe(key).items() if v is not None)

    async def process_item(self, client, key: ItemKey, ids_dir: Path,
                           args: argparse.Namespace, stats: ObjectStats,
                           progress: "Progress") -> None:
        """get details -> save JSON -> mark as imported, for one item. Logs one line."""
        fname = self.filename(key)
        out_dir = ids_dir.parent
        path = ids_dir / fname
        ident = self._ident(key)

        if args.skip_existing and path.exists():
            stats.skipped += 1
            log.info("ITEM SKIPPED %s %s %s | file already exists (--skip-existing)",
                     self.name, progress.tick(), ident)
            return

        calls = self.extraction_calls(client, key, args)
        results = await asyncio.gather(*calls.values(), return_exceptions=True)
        errors = [f"{sub}: {describe_error(r)}" for sub, r in zip(calls, results)
                  if isinstance(r, BaseException)]
        if errors:
            stats.extract_failed += 1
            log.error("ITEM FAILED %s %s %s | extraction failed; skipped, not marked as "
                      "imported | %s", self.name, progress.tick(), ident, "; ".join(errors))
            return
        try:
            # Save only once every call succeeded, so an item is never half-saved.
            for sub, payload in zip(calls, results):
                await write_json_async(out_dir / sub / fname, payload)
            stats.extracted += 1
        except Exception as exc:  # noqa: BLE001 - e.g. disk full / permissions
            stats.extract_failed += 1
            log.error("ITEM FAILED %s %s %s | could not save files; not marked as imported | %s",
                      self.name, progress.tick(), ident, describe_error(exc))
            return
        rel = " + ".join(f"{self.name}/{sub}/{fname}" for sub in calls)

        if args.no_mark_imported:
            log.info("ITEM OK %s %s %s | extracted (not marked as imported: "
                     "--no-mark-imported) -> %s", self.name, progress.tick(), ident, rel)
            return

        try:
            await self.mark_imported(client, key)
            stats.marked += 1
            log.info("ITEM OK %s %s %s | extracted and marked as imported -> %s",
                     self.name, progress.tick(), ident, rel)
        except Exception as exc:  # noqa: BLE001
            stats.mark_failed += 1
            log.error("ITEM FAILED %s %s %s | extracted -> %s, but marking as imported "
                      "failed | %s", self.name, progress.tick(), ident, rel, describe_error(exc))

    async def run_async(self, args: argparse.Namespace, stats: ObjectStats,
                        client=None) -> None:
        out_dir = args.data_dir / self.name
        if client is None:
            client = self.make_client(api_key=get_api_key(), timeout=args.timeout,
                                      max_concurrency=args.concurrency,
                                      retries=args.retries, backoff=args.backoff)
        async with client:
            filters = self.list_filters(args)
            found_key, items, first = await fetch_masterlist(
                self.list_method(client), list_keys=self.list_keys,
                page_size=args.page_size, max_pages=args.max_pages, **filters)
            stats.masterlist = len(items)
            await write_json_async(out_dir / "masterlist.json",
                                   merge_pages(first, found_key, items))
            log.info("MASTERLIST %s | %d entries (list field: %s) -> %s/masterlist.json",
                     self.name, len(items), found_key, self.name)

            if args.masterlist_only:
                return
            targets = self.select_targets(items, args)
            log.info("PROCESSING %s | %d item(s), concurrency %d, mark as imported: %s",
                     self.name, len(targets), args.concurrency,
                     "no" if args.no_mark_imported else "yes")
            progress = Progress(len(targets))
            await asyncio.gather(*(
                self.process_item(client, key, out_dir / "ids", args, stats, progress)
                for key in targets
            ))

    def run(self, args: argparse.Namespace, client=None) -> ObjectStats:
        """Run this object; logs OBJECT START/END. Never raises except on Ctrl+C."""
        stats = ObjectStats(self.name)
        filters = {k: v for k, v in self.list_filters(args).items() if v not in (None, False)}
        log.info("OBJECT START %s | filters=%s page_size=%d%s%s", self.name, filters or "{}",
                 args.page_size, " masterlist-only" if args.masterlist_only else "",
                 " no-mark-imported" if args.no_mark_imported else "")
        t0 = time.perf_counter()
        try:
            asyncio.run(self.run_async(args, stats, client=client))
        except KeyboardInterrupt:
            stats.interrupted = True
            raise
        except Exception as exc:  # noqa: BLE001 - e.g. masterlist request failed
            stats.error = describe_error(exc)
            log.error("OBJECT FAILED %s | %s", self.name, stats.error)
        finally:
            stats.seconds = time.perf_counter() - t0
            log.info("OBJECT END %s | status=%s %s | %.1fs", self.name, stats.status,
                     stats.counts(), stats.seconds)
        return stats


def merge_pages(first: dict, list_key: str | None, items: list) -> dict:
    """The API's own response schema: page 1's response with its list field holding
    the items of every page. All other fields (e.g. TotalCount) and the field order
    are kept exactly as the API returned them."""
    if list_key is None:  # no list field in the response: keep it as returned
        return first
    return {k: (items if k == list_key else v) for k, v in first.items()}


class Progress:
    """Counts finished items for '[n/total]' (safe: single event loop)."""

    def __init__(self, total: int) -> None:
        self.total, self.done = total, 0

    def tick(self) -> str:
        self.done += 1
        return f"[{self.done}/{self.total}]"
