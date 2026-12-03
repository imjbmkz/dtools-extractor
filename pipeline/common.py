"""Shared helpers: config, logging, JSON IO, async masterlist paging."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

log = logging.getLogger("dtools_extract")

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = ROOT_DIR / "data"


def setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # httpx logs every request at INFO; only show it in verbose mode
    logging.getLogger("httpx").setLevel(logging.DEBUG if verbose else logging.WARNING)


def get_api_key() -> str:
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT_DIR / ".env")
    except ImportError:  # dotenv is optional if the env var is already set
        pass
    key = os.getenv("DTOOLS_API_KEY")
    if not key:
        raise SystemExit("DTOOLS_API_KEY is not set (add it to .env or the environment).")
    return key


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def safe_filename(value: Any) -> str:
    """Make an id safe to use as a file name on Windows and Linux."""
    return re.sub(r'[<>:"/\\|?*\s]+', "_", str(value)).strip("._") or "unknown"


def write_json(path: Path, payload: Any) -> None:
    """Write JSON atomically (temp file + replace) so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, path)


async def write_json_async(path: Path, payload: Any) -> None:
    """write_json in a worker thread so file IO doesn't block other requests."""
    await asyncio.to_thread(write_json, path, payload)


def find_first(record: dict, keys: Iterable[str]) -> Any:
    """Return the first present (non-None) value among candidate keys (case-insensitive)."""
    lower = {k.lower(): v for k, v in record.items()}
    for key in keys:
        val = lower.get(key.lower())
        if val is not None:
            return val
    return None


def describe_error(exc: BaseException) -> str:
    """Short error text; includes the HTTP status and body snippet for HTTP errors."""
    response = getattr(exc, "response", None)
    if response is not None:
        body = (response.text or "")[:300].strip()
        return f"HTTP {response.status_code}: {body or exc}"
    return f"{type(exc).__name__}: {exc}"


def pick_list(response: dict, list_keys: Iterable[str]) -> tuple[str | None, list]:
    """Find the item list in a list response: first matching key, else first list field."""
    lower = {k.lower(): k for k in response}
    for key in list_keys:
        real = lower.get(key.lower())
        if real is not None and isinstance(response[real], list):
            return real, response[real]
    for key, value in response.items():
        if isinstance(value, list):
            return key, value
    return None, []


async def fetch_masterlist(
    method: Callable[..., Awaitable[dict]],
    *,
    list_keys: Iterable[str],
    page_size: int,
    max_pages: int | None = None,
    **filters: Any,
) -> tuple[str | None, list[dict]]:
    """Fetch all masterlist pages: page 1 first (for TotalCount), then the rest concurrently.

    Returns (response list key actually found, items). Concurrency is bounded by the
    async client's max_concurrency.
    """
    list_keys = list(list_keys)
    first = await method(page_number=1, page_size=page_size, **filters)
    key, page_items = pick_list(first, list_keys)
    items = list(page_items)
    total = find_first(first, ["TotalCount"])
    log.info("Page 1: %d item(s)%s (list field: %s)", len(items),
             f" of {total}" if total is not None else "", key)

    if total is None:
        # No total count: walk pages one after another until a short page.
        page, last = 1, len(items)
        while last == page_size and not (max_pages and page >= max_pages):
            page += 1
            _, page_items = pick_list(
                await method(page_number=page, page_size=page_size, **filters), list_keys)
            items.extend(page_items)
            last = len(page_items)
            log.info("Page %d: %d item(s)", page, last)
        return key, items

    pages = math.ceil(int(total) / page_size)
    if max_pages:
        pages = min(pages, max_pages)
    if pages > 1:
        log.info("Fetching pages 2-%d concurrently...", pages)
        rest = await asyncio.gather(*(
            method(page_number=p, page_size=page_size, **filters) for p in range(2, pages + 1)
        ))
        for response in rest:  # gather keeps page order
            items.extend(pick_list(response, list_keys)[1])
    return key, items
