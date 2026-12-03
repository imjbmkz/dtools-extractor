"""Projects extraction (async). Each change order is its own item:

    data/projects/ids/<id>.json        base project
    data/projects/ids/<id>_<co>.json   change order <co> of that project
"""
from __future__ import annotations

import argparse

from .common import find_first, safe_filename
from .runner import Extractor, ItemKey, cli

CO_KEYS = ["CONumber", "CoNumber", "ChangeOrderNumber", "ChangeOrderNo"]


def co_number_of(record: dict) -> str | None:
    """Change order number as a string, or None for the base project."""
    co = find_first(record, CO_KEYS)
    if co is None or str(co).strip() in ("", "0"):
        return None
    return str(co).strip()


def detail_filename(project_id: str, co_number: str | None) -> str:
    base = safe_filename(project_id)
    return f"{base}_{safe_filename(co_number)}.json" if co_number else f"{base}.json"


class ProjectsExtractor(Extractor):
    name = "projects"
    title = "projects and change orders"
    list_keys = ["Projects"]
    id_keys = ["Id", "ProjectId"]

    def make_client(self, **options):
        from dtools_si.aio import AsyncSubscribeProjectsAPI
        return AsyncSubscribeProjectsAPI(**options)

    def list_method(self, client):
        return client.get_projects

    def add_arguments(self, masterlist, detail):
        masterlist.add_argument("--project-number", help="Filter by project number.")
        masterlist.add_argument("--progress", dest="progresses", action="append",
                                help="Filter by progress. Repeat for several.")
        detail.add_argument("--aggregate-by", help="Passed to get_project(aggregate_by=...).")
        detail.add_argument("--get-adjustments-by-item", choices=["true", "false"],
                            help="Passed to get_project(get_adjustments_by_item=...).")

    def list_filters(self, args):
        return {**super().list_filters(args),
                "project_number": args.project_number,
                "progresses": args.progresses}

    def item_key(self, record):
        pid = find_first(record, self.id_keys)
        return None if pid is None else (str(pid), co_number_of(record))

    def filename(self, key: ItemKey) -> str:
        return detail_filename(*key)

    def label(self, key):
        pid, co = key
        return pid + (f" (CO {co})" if co else "")

    def describe(self, key):
        return {"id": key[0], "co_number": key[1]}

    async def get_detail(self, client, key, args: argparse.Namespace):
        pid, co = key
        return await client.get_project(
            project_id=pid,
            co_number=co,
            aggregate_by=args.aggregate_by,
            get_adjustments_by_item=(None if args.get_adjustments_by_item is None
                                     else args.get_adjustments_by_item == "true"),
        )

    async def mark_imported(self, client, key):
        pid, co = key
        return await client.mark_project_as_imported(project_id=pid, co_number=co)


EXTRACTOR = ProjectsExtractor()
build_parser = EXTRACTOR.build_parser
run = EXTRACTOR.run
main = EXTRACTOR.main

if __name__ == "__main__":
    cli(EXTRACTOR)
