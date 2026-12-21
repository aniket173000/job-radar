"""Daily job radar: polls each company's own careers site / ATS for Bengaluru or
remote-India backend roles and writes jobs.json, new_jobs.json, status.json, seen.json.

Stdlib only. Run: python radar.py [--profile muskan]  (--selftest runs the filter checks).
Profiles: "aniket" (software roles, 2-4 yrs; companies.json -> repo root) and
"muskan" (product roles, 0-2 yrs; companies_muskan.json -> muskan/).
"""
import datetime as dt
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
TODAY = dt.date.today().isoformat()

TITLE_OK = re.compile(r"engineer|developer|\bsde\b|\bswe\b|member of technical staff|\bmts\b|"
                      r"programmer|backend|back-end|platform|software", re.I)
TITLE_BAD = re.compile(r"\b((?<!technical )staff|principal|lead|manager|director|head|architect|vp|vice president|"
                       r"distinguished|fellow|intern|internship|trainee|graduate|apprentice|"
                       r"sales|support|customer|solutions? engineer|pre-?sales|recruit|"
                       r"qa|quality|test|sdet|verification|validation|frontend|front-end|front end|"
                       r"ios|android|mobile|ui|ux|designer|analog|rtl|asic|physical design|"
                       r"hardware|firmware|embedded|data scientist|scientist|research)\b", re.I)
LOC_OK = re.compile(r"bengaluru|bangalore|remote.{0,15}india|india.{0,15}remote|"
                    r"^\s*india\s*$|anywhere|apac", re.I)
YEARS = re.compile(r"\b(\d{1,2})(?!\d)\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(\d{1,2})?\s*\+?\s*(?:years|yrs|year)", re.I)


def min_years(text):
    """Smallest 'N years' requirement in text, ignoring 0/1 and anything >15 (dates, counts)."""
    if not text:
        return None
    vals = [int(m.group(1)) for m in YEARS.finditer(text) if 2 <= int(m.group(1)) <= 15]
    return min(vals) if vals else None


PROFILES = {
    "aniket": {"companies": "companies.json", "out": ".", "query": "software engineer", "max_years": 4,
               "ok": TITLE_OK, "bad": TITLE_BAD},
    "muskan": {"companies": "companies_muskan.json", "out": "muskan", "query": "product", "max_years": 2,
               "ok": re.compile(r"product|\bapm\b|\bpm\b", re.I),
               "bad": re.compile(r"\b(senior|sr|lead|principal|director|head|vp|vice president|group|staff|chief|"
                                 r"manager\s*(?:ii|iii|2|3)|engineer|engineering|developer|designer|design|"
                                 r"security|support|sales|scientist|architect|counsel|legal)\b", re.I)},
}
P = PROFILES["aniket"]  # set from --profile in __main__


def keep(title, location, years, prefiltered=False):
    if not P["ok"].search(title or "") or P["bad"].search(title or ""):
        return False
    # Workday shows "2 Locations" for multi-city jobs; its search text already includes Bangalore.
    if not prefiltered and not LOC_OK.search(location or "") and not re.match(r"\d+ Locations", location or ""):
        return False
    return years is None or years <= P["max_years"]  # Aniket 2-4 yrs, Muskan 0-2 yrs


def strip_tags(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def req(url, data=None, headers=None, tries=4):
    h = {"User-Agent": UA, "Accept": "application/json, text/html;q=0.9, */*;q=0.8"}
    h.update(headers or {})
    body = json.dumps(data).encode() if data is not None else None
    if body is not None:
        h["Content-Type"] = "application/json"
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, body, h), timeout=40) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if i == tries - 1 or e.code not in (429, 500, 502, 503, 504):
                raise
            wait = e.headers.get("Retry-After", "")
            time.sleep(min(int(wait), 60) if wait.isdigit() else 15 * (i + 1))  # back off on rate limits
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1))


def job(c, title, location, url, posted=None, text=None, years=None):
    return {"company": c["name"], "title": strip_tags(title), "location": strip_tags(location or ""),
            "url": url, "posted": (posted or "")[:10],
            "min_years": years if years is not None else min_years(strip_tags(text)),
            "source": c["type"]}


# ---------- one fetcher per ATS type: each returns a list of job dicts ----------

def greenhouse(c):
    out = []
    host = "boards-api.eu.greenhouse.io" if c.get("region") == "eu" else "boards-api.greenhouse.io"
    for tok in [c["token"]] + c.get("extra_tokens", []):
        d = json.loads(req(f"https://{host}/v1/boards/{tok}/jobs?content=true"))
        for j in d.get("jobs", []):
            out.append(job(c, j["title"], (j.get("location") or {}).get("name"), j["absolute_url"],
                           j.get("updated_at"), html.unescape(j.get("content", ""))))
    return out


def lever(c):
    d = json.loads(req(f"https://api.lever.co/v0/postings/{c['token']}?mode=json"))
    return [job(c, j["text"], (j.get("categories") or {}).get("location"), j["hostedUrl"],
                dt.datetime.utcfromtimestamp(j.get("createdAt", 0) / 1000).date().isoformat(),
                j.get("descriptionPlain", "") + " " + json.dumps(j.get("lists", [])))
            for j in d]


def ashby(c):
    d = json.loads(req(f"https://api.ashbyhq.com/posting-api/job-board/{c['token']}"))
    out = []
    for j in d.get("jobs", []):
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations", [])]
        if j.get("isRemote"):
            locs.append("Remote " + " ".join(locs))
        out.append(job(c, j["title"], " / ".join(locs), j.get("jobUrl"), j.get("publishedAt"),
                       j.get("descriptionPlain")))
    return out


LOC_FACET = re.compile(r"\bindia\b|bengaluru|bangalore", re.I)


def india_facets(facets, param=None, found=None):
    """Walk Workday's facet tree and collect {facetParameter: [ids]} for India / Bengaluru values."""
    found = {} if found is None else found
    for f in facets or []:
        p = f.get("facetParameter", param)
        if f.get("id") and LOC_FACET.search(f.get("descriptor", "")):
            found.setdefault(p, []).append(f["id"])
        india_facets(f.get("values"), p, found)
    # A country facet is enough; city facets only when no country facet exists.
    country = {k: v for k, v in found.items() if "country" in (k or "").lower()}
    return country or found


def workday(c):
    base = f"https://{c['tenant']}.wd{c['wd']}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{c['tenant']}/{c['site']}/jobs"
    hdr = {"Origin": base, "Referer": f"{base}/{c['site']}", "Accept-Language": "en-US,en;q=0.9"}
    q = c.get("search", P["query"])
    time.sleep(6)  # Workday rate-limits GitHub's IPs across all tenants, so go slowly
    first = json.loads(req(api, {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": q}, hdr))
    facets = india_facets(first.get("facets"))
    # Location words in searchText only match descriptions, so prefer the India location filter.
    searches = [(facets, q)] if facets else [({}, q + " Bangalore"), ({}, q + " India")]
    out = []
    for applied, text in searches:
        for off in range(0, 100, 20):
            time.sleep(6)
            d = json.loads(req(api, {"appliedFacets": applied, "limit": 20, "offset": off, "searchText": text}, hdr))
            posts = d.get("jobPostings", [])
            for j in posts:
                out.append(job(c, j.get("title"), j.get("locationsText"),
                               f"{base}/{c['site']}{j.get('externalPath', '')}", j.get("postedOn")))
            if len(posts) < 20:
                break
    return dedupe(out)


def smartrecruiters(c):
    out = []
    for off in range(0, 300, 100):
        d = json.loads(req(f"https://api.smartrecruiters.com/v1/companies/{c['id']}/postings"
                           f"?country=in&limit=100&offset={off}"))
        for j in d.get("content", []):
            loc = j.get("location") or {}
            where = f"{loc.get('city', '')}, {loc.get('country', '')}" + (" remote" if loc.get("remote") else "")
            out.append(job(c, j["name"], where, f"https://jobs.smartrecruiters.com/{c['id']}/{j['id']}",
                           j.get("releasedDate"), j["name"]))  # titles often carry "3-5 years"
        if len(d.get("content", [])) < 100:
            break
    return out


def eightfold(c):
    out = []
    for start in range(0, 100, 10):
        q = urllib.parse.urlencode({"domain": c["domain"], "query": c.get("search", P["query"]),
                                    "location": "Bangalore", "start": start})
        d = json.loads(req(f"https://{c['host']}/api/pcsx/search?{q}"))
        posts = (d.get("data") or d).get("positions", [])
        for j in posts:
            loc = j.get("locations") or j.get("location") or ""
            ts = j.get("postedTs") or j.get("t_create")
            posted = dt.datetime.utcfromtimestamp(ts).date().isoformat() if isinstance(ts, (int, float)) else ""
            out.append(job(c, j.get("name") or j.get("title"), " / ".join(loc) if isinstance(loc, list) else loc,
                           f"https://{c['host']}/careers/job/{j.get('id')}?domain={c['domain']}", posted))
        if len(posts) < 10:
            break
    return out


def oracle_hcm(c):
    finder = f"findReqs;siteNumber={c['site']},keyword={c.get('search', P['query'])},location=India,limit=100"
    url = (f"https://{c['host']}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
           f"&expand=requisitionList.secondaryLocations&finder={urllib.parse.quote(finder, safe='')}")
    d = json.loads(req(url))
    out = []
    for item in d.get("items", []):
        for j in item.get("requisitionList", []):
            link = c.get("job_url", f"https://{c['host']}/hcmUI/CandidateExperience/en/sites/{c['site']}/job/{{id}}")
            out.append(job(c, j.get("Title"), j.get("PrimaryLocation"), link.format(id=j.get("Id")),
                           j.get("PostedDate"), j.get("ShortDescriptionStr")))
    return out


def amazon(c):
    out = []
    for off in range(0, 500, 100):
        q = urllib.parse.urlencode({"base_query": "software development engineer" if P["query"] == "software engineer" else P["query"],
                                    "normalized_country_code[]": "IND", "result_limit": 100, "offset": off})
        d = json.loads(req(f"https://www.amazon.jobs/en/search.json?{q}"))
        for j in d.get("jobs", []):
            out.append(job(c, j["title"], j.get("normalized_location") or j.get("location"),
                           "https://www.amazon.jobs" + j["job_path"], j.get("posted_date"),
                           j.get("basic_qualifications")))
        if len(d.get("jobs", [])) < 100:
            break
    return out


def jibe(c):
    out = []
    for page in range(1, 4):
        q = urllib.parse.urlencode({"keywords": c.get("search", P["query"]), "location": "Bangalore", "page": page})
        d = json.loads(req(f"https://{c['host']}/api/jobs?{q}"))
        for j in d.get("jobs", []):
            j = j.get("data", j)
            url = j.get("apply_url") or f"https://{c['host']}/jobs/{j.get('slug') or j.get('req_id')}"
            out.append(job(c, j.get("title"), j.get("full_location") or j.get("location_name") or j.get("city"),
                           url, j.get("posted_date") or j.get("create_date"), j.get("description")))
        if len(d.get("jobs", [])) < 10:
            break
    return out


def atlassian(c):
    d = json.loads(req("https://www.atlassian.com/endpoint/careers/listings"))
    out = []
    for j in d if isinstance(d, list) else d.get("listings", []):
        locs = j.get("locations") or [j.get("location", "")]
        out.append(job(c, j.get("title"), " / ".join(map(str, locs)),
                       f"https://www.atlassian.com/company/careers/details/{j.get('id')}",
                       j.get("updatedDate") or j.get("postedDate"), j.get("overview", "") + j.get("qualifications", "")))
    return out


def rippling(c):
    d = json.loads(req(f"https://ats.rippling.com/api/v2/board/{c['token']}/jobs?page=0&pageSize=500"))
    items = d.get("items") or d.get("results") or (d if isinstance(d, list) else [])
    out = []
    for j in items:
        loc = j.get("locations") or j.get("workLocation") or j.get("location") or ""
        if isinstance(loc, list):
            loc = " / ".join(x.get("name", str(x)) if isinstance(x, dict) else str(x) for x in loc)
        out.append(job(c, j.get("name") or j.get("title"), str(loc),
                       j.get("url") or f"https://ats.rippling.com/{c['token']}/jobs/{j.get('id')}"))
    return out


def google_html(c):
    out = []
    for page in range(1, 6):
        s = req(c["careers_url"] + f"&page={page}")
        found = set(re.findall(r'href="(?:\./)?jobs/results/(\d+)-([a-z0-9-]+)', s))
        for jid, slug in found:
            title = slug.replace("-", " ").title()
            m = re.search(r"<h3[^>]*>([^<]{5,160})</h3>[\s\S]{0,3000}?jobs/results/" + jid, s)
            out.append(job(c, m.group(1) if m else title, "Bengaluru, India",
                           f"https://www.google.com/about/careers/applications/jobs/results/{jid}-{slug}"))
        if not found:
            break
    return dedupe(out)


def html_list(c):
    """Generic server-rendered careers page: job links matched by link_re, title from anchor text."""
    out = []
    for base_url in c.get("urls", [c.get("url")]):
        for p in range(1, c.get("pages", 1) + 1):
            s = req(base_url.format(page=p, page0=p - 1, row=(p - 1) * 25))
            hits = 0
            # Match the href alone: job cards often wrap long markup, so the anchor body can be large.
            for m in re.finditer(r'href="([^"]*?' + c["link_re"] + r')"[^>]*>', s):
                href = m.group(1)
                end = s.find("</a>", m.end(), m.end() + 4000)
                text = strip_tags(s[m.end(): end]) if end != -1 else ""
                slug = href.rstrip("/").split("/")[-1].replace("-", " ")
                title = text if 3 < len(text) <= 150 else slug
                ctx = text + " " + strip_tags(s[m.end(): m.end() + 1500]) if c.get("loc_from_context") else ""
                out.append(job(c, title, ctx or "Bengaluru (from page filter)",
                               urllib.parse.urljoin(c["base"], href), text=text))
                hits += 1
            if hits == 0 or "{" not in base_url:
                break
    return dedupe(out)


def workable(c):
    d = json.loads(req(f"https://apply.workable.com/api/v1/widget/accounts/{c['token']}"))
    return [job(c, j.get("title"), f"{j.get('city', '')}, {j.get('country', '')}" + (" remote" if j.get("telecommuting") else ""),
                j.get("url") or f"https://apply.workable.com/{c['token']}/j/{j.get('shortcode')}/",
                j.get("published_on") or j.get("created_at"))
            for j in d.get("jobs", [])]


# Small ATSs with server-rendered boards: read as html lists (location from the card text).
BOARD = {"kula": ("https://careers.kula.ai/{t}", "https://careers.kula.ai", r"/{t}/\d+[^\"'?#]*"),
         "applytojob": ("https://{t}.applytojob.com/apply", "https://{t}.applytojob.com", r"/apply/[A-Za-z0-9]+/[^\"'?#]+"),
         "freshteam": ("https://{t}.freshteam.com/jobs", "https://{t}.freshteam.com", r"/jobs/[A-Za-z0-9_-]+/[^\"'?#]+")}


def board(c):
    url, base, link = (x.replace("{t}", c["token"]) for x in BOARD[c["type"]])
    return html_list({**c, "url": url, "base": base, "link_re": link, "loc_from_context": True, "pages": 1})


FETCH = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "workday": workday,
         "smartrecruiters": smartrecruiters, "eightfold": eightfold, "oracle_hcm": oracle_hcm,
         "amazon": amazon, "jibe": jibe, "atlassian": atlassian, "rippling": rippling,
         "google_html": google_html, "html": html_list, "workable": workable,
         "kula": board, "applytojob": board, "freshteam": board}


def dedupe(jobs):
    seen, out = set(), []
    for j in jobs:
        if j["url"] not in seen:
            seen.add(j["url"])
            out.append(j)
    return out


def run_company(c):
    if c["type"] not in FETCH:
        return c, [], {"status": "manual" if c["type"] == "chrome" else "skipped", "note": c.get("note", "")}
    try:
        raw = FETCH[c["type"]](c)
        pre = c.get("prefiltered", c["type"] in ("google_html",))
        kept = [j for j in raw if keep(j["title"], j["location"], j["min_years"], pre)]
        # 0 jobs read usually means the page layout changed or the site served a bot page
        return c, kept, {"status": "ok" if raw else "empty", "fetched": len(raw), "kept": len(kept)}
    except Exception as e:  # one broken site must not stop the run
        return c, [], {"status": "error", "error": f"{type(e).__name__}: {str(e)[:200]}"}


def main():
    import os
    out = P["out"]
    os.makedirs(out, exist_ok=True)
    path = lambda name: os.path.join(out, name)
    companies = json.load(open(P["companies"]))
    try:
        seen = json.load(open(path("seen.json")))
    except FileNotFoundError:
        seen = {}
    jobs, status = [], {}
    wd = [c for c in companies if c["type"] == "workday"]
    rest = [c for c in companies if c["type"] != "workday"]
    with ThreadPoolExecutor(max_workers=3) as ex:
        # Workday tenants share one rate limit, so they run one at a time beside the others.
        wd_results = ex.submit(lambda: [run_company(c) for c in wd])
        results = list(ex.map(run_company, rest)) + wd_results.result()
    for c, kept, st in results:
        status[c["name"]] = st
        jobs.extend(kept)
    jobs = dedupe(jobs)
    for j in jobs:
        seen.setdefault(j["url"], TODAY)
        j["first_seen"] = seen[j["url"]]
    # "New" = first seen today or yesterday, so a reader that runs once a day never misses a run.
    since = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    new = [j for j in jobs if j["first_seen"] >= since]
    jobs.sort(key=lambda j: (j["first_seen"], j["company"]), reverse=True)
    summary = {"run_date": TODAY, "companies": len(companies), "jobs": len(jobs), "new": len(new),
               "ok": sum(s["status"] == "ok" for s in status.values()),
               "errors": sorted(k for k, s in status.items() if s["status"] == "error"),
               "empty": sorted(k for k, s in status.items() if s["status"] == "empty"),
               "manual_chrome": sorted(k for k, s in status.items() if s["status"] == "manual")}
    json.dump(jobs, open(path("jobs.json"), "w"), indent=1, ensure_ascii=False)
    json.dump({"summary": summary, "new": new}, open(path("new_jobs.json"), "w"), indent=1, ensure_ascii=False)
    json.dump({"summary": summary, "companies": status}, open(path("status.json"), "w"), indent=1, ensure_ascii=False)
    json.dump(seen, open(path("seen.json"), "w"), indent=0, sort_keys=True)
    print(json.dumps(summary, indent=1))


def selftest():
    assert min_years("5+ years of backend experience; 2 years Go") == 2
    assert min_years("3-5 years") == 3 and min_years("Founded 1998, 100 years") is None
    assert keep("Software Engineer II, Backend", "Bengaluru, India", 3)
    assert keep("SDE 2", "Remote - India", None)
    assert not keep("Senior Software Engineer", "Bengaluru", 5)          # 5+ ask
    assert not keep("Staff Software Engineer", "Bangalore", None)         # staff
    assert not keep("Software Engineer III", "Seattle, WA", 3)            # wrong city
    assert not keep("Sales Engineer", "Bengaluru", 2)                     # not eng
    assert keep("Member of Technical Staff 3", "Bangalore", 4)           # MTS is fine
    global P
    P = PROFILES["muskan"]
    assert keep("Associate Product Manager", "Bengaluru", None)
    assert keep("Product Analyst", "Remote - India", 1) and keep("Product Management Intern", "Bangalore", None)
    assert not keep("Senior Product Manager", "Bengaluru", None)
    assert not keep("Product Manager", "Bengaluru", 4)                     # 4+ ask
    assert not keep("Product Engineer", "Bengaluru", 2) and not keep("Product Designer", "Bengaluru", 1)
    assert not keep("Software Engineer II", "Bengaluru", 2)                # not a product role
    P = PROFILES["aniket"]
    print("selftest ok")


if __name__ == "__main__":
    if "--profile" in sys.argv:
        P = PROFILES[sys.argv[sys.argv.index("--profile") + 1]]
    selftest() if "--selftest" in sys.argv else main()
