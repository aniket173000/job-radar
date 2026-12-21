# job-radar

Checks companies' own careers sites twice a day (07:10 and 17:10 IST) for two profiles:
- Aniket (default): Bengaluru / remote-India backend roles asking 2–4 years. `companies.json` → repo root.
- Muskan (`--profile muskan`): Bengaluru / remote-India product roles (APM, Product Analyst, Product Ops,
  PM intern…) asking 0–2 years. `companies_muskan.json` → `muskan/`.

`new_jobs.json` lists roles first seen today or yesterday.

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
