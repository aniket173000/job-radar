# job-radar

Checks ~80 companies' own careers sites every morning (07:10 IST) and lists
Bengaluru / remote-India backend roles asking 2–4 years.

- `companies.json` – each company's careers site and job-board API (edit to add/remove companies).
- `radar.py` – the scraper (Python stdlib only). `python radar.py --selftest` checks the filters.
- Outputs, committed daily by the workflow:
  - `new_jobs.json` – roles first seen today (plus a summary).
  - `jobs.json` – every matching role currently open.
  - `status.json` – per-company result: ok / error / manual (needs a browser).
  - `seen.json` – first-seen date per job URL.

Filters: title looks like a software/backend role and not Staff/Principal/Lead/Manager,
location is Bengaluru or remote-India, and the smallest "N years" in the posting is 4 or less
(a coarse cut; the daily Claude run re-checks the full posting).

Companies marked `"type": "chrome"` have no public listing API and are checked by the
Claude run in a browser instead.
