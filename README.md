# D-Tools SI extraction pipeline

Extracts D-Tools SI "Subscribe" objects to JSON using the
[`dtools-si`](https://pypi.org/project/dtools-si/) wrapper's async client (`dtools_si.aio`, 0.3.0+).

Objects: **projects**, **timesheets**, **tasks**, **service_orders**, **service_plans**.

## Setup (Python 3.11+)

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (source .venv/bin/activate on Linux/macOS)
pip install -r requirements.txt     # installs dtools-si[async] from GitHub until 0.3.0 is on PyPI
copy .env.example .env          # then put your key in DTOOLS_API_KEY
```

## Usage

One entry point; the first argument is the object to extract:

```bash
python extract.py -h                  # list objects
python extract.py <object> -h         # options for that object
python extract.py <object> [options]
```

| Object | Output | Object-specific options |
|---|---|---|
| `projects` | `ids/<id>.json`, change orders as `ids/<id>_<co>.json` | `--project-number`, `--progress`, `--aggregate-by`, `--get-adjustments-by-item` |
| `timesheets` | `ids/<id>.json` | – |
| `tasks` | `ids/<id>.json` + `site_notes/<id>.json` | `--progress`, `--project-id`, `--no-site-notes` |
| `service_orders` | `ids/<id>.json` + `site_notes/<id>.json` | `--progress`, `--no-site-notes` |
| `service_plans` | `ids/<id>.json` | `--status` |

All objects share the masterlist filters `--include-imported`, `--include-deleted`,
`--search-text`, `--client`, and the run/logging options. Each object only accepts its own
extra options (e.g. `--project-number` is projects-only). Every object also writes
`data/<object>/masterlist.json`.

For tasks and service orders, the Mobile Install site notes are part of the extraction: if
either the details or the site notes call fails, nothing is saved for that item and it is not
marked as imported. Use `--no-site-notes` to skip them.

### Run every object: `all`

```bash
python extract.py all                                    # every object, new items only
python extract.py all --include-imported --no-mark-imported
python extract.py all --objects timesheets projects      # chosen objects, in that order
python extract.py all --skip projects
python extract.py all --fail-fast                        # stop at the first object that fails
```

- Objects run one after another; each one still fetches its items concurrently.
- `all` accepts the options every object shares (filters, paging, run control).
  Object-specific options (e.g. `--project-number`) keep their defaults; run that object
  on its own to set them.
- If an object fails (e.g. its masterlist request errors), the rest still run unless
  `--fail-fast` is set. The `RUN END` log line has every object's counts, and the exit code
  is 1 if any object failed or had failed items.

## Flow

1. Fetch **all** masterlist pages first (so marking items as imported can't shift pages).
   Page 1 comes first to read `TotalCount`; the remaining pages are fetched concurrently.
2. Save the masterlist to `data/<object>/masterlist.json`.
3. Process all entries **concurrently** (up to `--concurrency` requests in flight). Each entry
   still runs in order: get the details by id, save to `data/<object>/ids/`, then mark it as
   imported. An item is marked only after its JSON is saved.

## Projects

```bash
python extract.py projects                                     # new (not yet imported) projects
python extract.py projects --include-imported --no-mark-imported   # full re-pull, leave flags alone
python extract.py projects --masterlist-only --include-imported --include-deleted
python extract.py projects --only-id <project-id> --no-mark-imported -v
python extract.py projects -h                                  # all options
```

| Option | Purpose |
|---|---|
| `--include-imported` / `--include-archived` / `--include-deleted` | Masterlist filters (API defaults are false) |
| `--search-text`, `--project-number`, `--client` (repeatable), `--progress` (repeatable) | Masterlist filters |
| `--page-size`, `--max-pages` | Paging |
| `--aggregate-by`, `--get-adjustments-by-item` | Passed to `get_project` |
| `--masterlist-only` | Only save the masterlist |
| `--no-mark-imported` | Don't mark items as imported (safe for testing) |
| `--skip-existing`, `--only-id`, `--limit` | Limit what gets processed |
| `--concurrency` | Max API requests in flight at once (default 5). Lower it if you hit rate limits |
| `--retries`, `--backoff` | Retries on network errors / HTTP 429 / 5xx, waiting `backoff * 2**attempt` s (a `Retry-After` header wins) |
| `--timeout` | Request timeout in seconds (default 60) |
| `--data-dir` | Output root (default `./data`) |

### Output

```
data/projects/masterlist.json        all pages merged, in the API's own response schema
data/projects/ids/<id>.json          base project
data/projects/ids/<id>_<co>.json     change order <co>, e.g. proj1_1.json
```

The script exits with code 1 if any item failed, so a scheduler can flag the run.

## Time sheets

```bash
python extract.py timesheets --include-imported --no-mark-imported --limit 20 -v   # safe first test
python extract.py timesheets                                   # new (not yet imported) time sheets
python extract.py timesheets --masterlist-only --include-imported --include-deleted
python extract.py timesheets -h
```

Options are the same as projects (masterlist filters: `--include-imported`, `--include-deleted`,
`--search-text`, `--client`), without the project-only ones (`--project-number`, `--progress`,
`--aggregate-by`, `--get-adjustments-by-item`).

```
data/timesheets/masterlist.json
data/timesheets/ids/<timesheet id>.json
```

## Logging

All objects log to one file in `logs/` (change with `--log-dir`), and to the console:

```
logs/extract_2026-12-03.log      a new file every day
logs/extract_2026-12-03_1.log    ...and a new one once the current file reaches --log-max-mb (default 10)
```

Files older than `--log-retention-days` (default 30, `0` = keep all) are deleted. Every line has
the run id (`run=20261203-223001`), and runs are separated by blank lines.

| Search for | Meaning |
|---|---|
| `RUN START` / `RUN END` | Start/end of a run; `RUN END` has status and counts per object |
| `RUN BLOCKED` | A run didn't start because another one was still running |
| `OBJECT START` / `OBJECT END` | One object; `OBJECT END` has its status and counts |
| `OBJECT FAILED` | An object stopped, e.g. its masterlist request failed |
| `ITEM OK` | Extracted (and marked as imported, unless `--no-mark-imported`) |
| `ITEM FAILED` | Extraction failed (item skipped, **not** marked) or marking failed (file was saved) |
| `ITEM SKIPPED` | Skipped by `--skip-existing`, or a masterlist entry without an id |

Statuses: `OK`, `PARTIAL` (some items failed), `FAILED` (an object stopped), `INTERRUPTED`.
`-v` adds paging and HTTP request details.

## Scheduling (Windows Task Scheduler)

Only one run can be active at a time (lock file `.extract.lock`). A run that starts while
another is still going logs `RUN BLOCKED` and exits. The lock is released automatically
if a run crashes.

| Exit code | Meaning |
|---|---|
| 0 | Everything succeeded |
| 1 | Something failed (see `ITEM FAILED` / `OBJECT FAILED` in the log) |
| 2 | Not started: another run in progress |
| 130 | Interrupted (Ctrl+C) |

Task settings:
- Program: `<folder>\.venv\Scripts\python.exe`
- Arguments: `extract.py all`
- Start in: `<folder>`
- Settings tab: "If the task is already running: Do not start a new instance"

Manual full refresh: `python extract.py all --include-imported` (blocked if the scheduled run
is in progress; just run it again afterwards).

## Code layout

| File | Purpose |
|---|---|
| `pipeline/runner.py` | Shared async flow and CLI options (`Extractor` base class) |
| `pipeline/common.py` | Helpers: config, JSON writing, masterlist paging |
| `pipeline/logs.py` | Daily + size rotating log file, run id on every line |
| `pipeline/lock.py` | Single-run lock |
| `pipeline/projects.py` | Projects + change orders (`<id>_<co>.json` naming) |
| `pipeline/timesheets.py` | Time sheets |
| `pipeline/tasks.py` | Tasks (+ site notes) |
| `pipeline/service_orders.py` | Service orders (+ site notes) |
| `pipeline/service_plans.py` | Service plans |

| `pipeline/registry.py` | Objects available to `extract.py` |
| `extract.py` | Single command-line entry point |

To add an object, subclass `Extractor` (client, list method, detail and mark-as-imported
calls) and add it to `pipeline/registry.py`; it then appears in `extract.py`.

## Notes

- The list field name in each response is detected (e.g. `Projects`, `TimeSheets`); the
  `MASTERLIST` log line shows which field was found.
- Files keep the API's response schema: detail files are saved exactly as returned, and
  `masterlist.json` is page 1's response with every page's items in its list field (other
  fields such as `TotalCount` keep their original values and order). No ETL metadata is added.
- Log lines are printed as items finish, so `[n/total]` order differs from masterlist order.
- Id and change-order fields are read from `Id`/`ProjectId` and `CONumber`/`CoNumber`/
  `ChangeOrderNumber` (see `ID_KEYS` / `CO_KEYS` in `pipeline/projects.py`). A missing,
  empty or `0` change order counts as the base project.
