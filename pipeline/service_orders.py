"""Service orders extraction (async).

    data/service_orders/masterlist.json
    data/service_orders/ids/<service order id>.json
    data/service_orders/site_notes/<service order id>.json   Mobile Install site notes
                                                             (skip with --no-site-notes)
"""
from __future__ import annotations

from .runner import Extractor


class ServiceOrdersExtractor(Extractor):
    name = "service_orders"
    title = "service orders"
    list_keys = ["ServiceOrders", "Items"]
    id_keys = ["Id", "ServiceOrderId"]
    has_site_notes = True

    def make_client(self, **options):
        from dtools_si.aio import AsyncSubscribeServiceOrdersAPI
        return AsyncSubscribeServiceOrdersAPI(**options)

    def list_method(self, client):
        return client.get_service_orders

    def add_arguments(self, masterlist, detail):
        masterlist.add_argument("--progress", dest="progresses", action="append",
                                help="Filter by progress. Repeat for several.")

    def list_filters(self, args):
        return {**super().list_filters(args), "progresses": args.progresses}

    async def get_detail(self, client, key, args):
        return await client.get_service_order(service_order_id=key[0])

    async def get_site_notes(self, client, key):
        return await client.get_mobile_install_site_notes(service_order_id=key[0])

    async def mark_imported(self, client, key):
        return await client.mark_service_order_as_imported(service_order_id=key[0])
