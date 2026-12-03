"""All extractable D-Tools SI objects, keyed by the name used on the command line.
The order here is the order `extract.py all` runs them in."""
from __future__ import annotations

from .projects import ProjectsExtractor
from .runner import Extractor
from .service_orders import ServiceOrdersExtractor
from .service_plans import ServicePlansExtractor
from .tasks import TasksExtractor
from .timesheets import TimeSheetsExtractor

EXTRACTORS: dict[str, Extractor] = {
    extractor.name: extractor
    for extractor in (
        ProjectsExtractor(),
        TimeSheetsExtractor(),
        TasksExtractor(),
        ServiceOrdersExtractor(),
        ServicePlansExtractor(),
    )
}
