"""Tasks extraction (async).

    data/tasks/masterlist.json
    data/tasks/ids/<task id>.json
    data/tasks/site_notes/<task id>.json   Mobile Install site notes (skip with --no-site-notes)
"""
from __future__ import annotations

from .runner import Extractor


class TasksExtractor(Extractor):
    name = "tasks"
    title = "tasks"
    list_keys = ["Tasks", "Items"]
    id_keys = ["Id", "TaskId"]
    has_site_notes = True

    def make_client(self, **options):
        from dtools_si.aio import AsyncSubscribeTasksAPI
        return AsyncSubscribeTasksAPI(**options)

    def list_method(self, client):
        return client.get_tasks

    def add_arguments(self, masterlist, detail):
        masterlist.add_argument("--progress", dest="progresses", action="append",
                                help="Filter by progress. Repeat for several.")
        masterlist.add_argument("--project-id", help="Only tasks of this project id.")

    def list_filters(self, args):
        return {**super().list_filters(args),
                "progresses": args.progresses,
                "project_id": args.project_id}

    async def get_detail(self, client, key, args):
        return await client.get_task(task_id=key[0])

    async def get_site_notes(self, client, key):
        return await client.get_mobile_install_site_notes(task_id=key[0])

    async def mark_imported(self, client, key):
        return await client.mark_task_as_imported(task_id=key[0])
