"""All extractable D-Tools SI objects, keyed by the name used on the command line."""
from __future__ import annotations

from .projects import ProjectsExtractor
from .runner import Extractor
from .timesheets import TimeSheetsExtractor

# Add new objects here (tasks, service orders, service plans, ...).
EXTRACTORS: dict[str, Extractor] = {
    extractor.name: extractor
    for extractor in (
        ProjectsExtractor(),
        TimeSheetsExtractor(),
    )
}
