"""Time sheets extraction (async).

    data/timesheets/masterlist.json
    data/timesheets/ids/<timesheet id>.json
"""
from __future__ import annotations

from .runner import Extractor, cli


class TimeSheetsExtractor(Extractor):
    name = "timesheets"
    title = "time sheets"
    # The response field name isn't documented; the runner also falls back to the
    # first list field in the response and records the field it found in the log.
    list_keys = ["TimeSheets", "Timesheets", "TimeSheet", "Items"]
    id_keys = ["Id", "TimeSheetId", "TimesheetId"]

    def make_client(self, **options):
        from dtools_si.aio import AsyncSubscribeTimeSheetsAPI
        return AsyncSubscribeTimeSheetsAPI(**options)

    def list_method(self, client):
        return client.get_timesheets

    # list_filters: the shared defaults (include_imported, include_deleted,
    # search_text, clients) match get_timesheets exactly.

    async def get_detail(self, client, key, args):
        return await client.get_timesheet(timesheet_id=key[0])

    async def mark_imported(self, client, key):
        return await client.mark_timesheet_as_imported(timesheet_id=key[0])


EXTRACTOR = TimeSheetsExtractor()
build_parser = EXTRACTOR.build_parser
run = EXTRACTOR.run
main = EXTRACTOR.main

if __name__ == "__main__":
    cli(EXTRACTOR)
