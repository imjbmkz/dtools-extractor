"""Service plans extraction (async).

    data/service_plans/masterlist.json
    data/service_plans/ids/<service plan id>.json
"""
from __future__ import annotations

from .runner import Extractor


class ServicePlansExtractor(Extractor):
    name = "service_plans"
    title = "service plans"
    list_keys = ["ServicePlans", "Items"]
    id_keys = ["Id", "ServicePlanId"]

    def make_client(self, **options):
        from dtools_si.aio import AsyncSubscribeServicePlansAPI
        return AsyncSubscribeServicePlansAPI(**options)

    def list_method(self, client):
        return client.get_service_plans

    def add_arguments(self, masterlist, detail):
        masterlist.add_argument("--status", dest="statuses", action="append",
                                help="Filter by status. Repeat for several.")

    def list_filters(self, args):
        return {**super().list_filters(args), "statuses": args.statuses}

    async def get_detail(self, client, key, args):
        return await client.get_service_plan(service_plan_id=key[0])

    async def mark_imported(self, client, key):
        return await client.mark_service_plan_as_imported(service_plan_id=key[0])
