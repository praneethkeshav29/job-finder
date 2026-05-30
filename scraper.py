import requests
import time
import hashlib
import logging
from datetime import datetime, timezone, timedelta
from database import get_companies, job_exists, delete_stale_jobs
from visa_filter import check_visa

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
}

# Max requests per second per ATS (enforced via sleep after each request)
RATE_SLEEP = {
    "greenhouse": 0.5,
    "lever":      0.5,
    "ashby":      0.5,
    "workday":    1.0,
}

TARGET_TITLES = [
    "senior software engineer",
    "senior engineer, software",
    "senior engineer",
    "senior software engineer i",
    "senior software engineer ii",
    "senior software engineer, backend",
    "senior software engineer 2",
    "senior software developer",
    "senior software engineering",
    "senior software engineer - backend",
    "staff software engineer",
    "senior backend engineer",
]

US_STATE_ABBREVS = {
    "AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA","HI","ID","IL","IN","IA",
    "KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ",
    "NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT",
    "VA","WA","WV","WI","WY","DC",
}

def is_us_location(location: str) -> bool:
    """Returns True only if location is a specific US city/state. Excludes Remote and unknown."""
    if not location:
        return False
    loc = location.strip()
    upper = loc.upper()
    if any(kw in upper for kw in ("REMOTE", "ANYWHERE", "DISTRIBUTED", "WORK FROM HOME", "WFH")):
        return False
    if any(kw in upper for kw in ("UNITED STATES", "USA")):
        return True
    # "City, ST" pattern — any token is a US state abbreviation
    parts = [p.strip().rstrip(".") for p in loc.replace(",", " ").split()]
    if any(p.upper() in US_STATE_ABBREVS for p in parts):
        return True
    return False


def is_excluded_location(location: str, excluded_terms: list[str]) -> bool:
    """True if location matches any excluded term. 2-letter terms match tokens
    (so "TX" won't accidentally fire on "Texas"); longer terms match substrings."""
    if not location or not excluded_terms:
        return False
    loc = location.strip()
    upper = loc.upper()
    tokens = {p.strip().rstrip(".").upper() for p in loc.replace(",", " ").split()}
    for term in excluded_terms:
        t = (term or "").strip().upper()
        if not t:
            continue
        if len(t) == 2 and t.isalpha():
            if t in tokens:
                return True
        else:
            if t in upper:
                return True
    return False


EXCLUDE_TITLE_TERMS = [
    "manager", "director", "vp ", "vice president", "principal",
    "qa ", "quality assurance", "data engineer", "machine learning",
    "ml engineer", "devops", "site reliability", "sre", "security engineer",
    "android", "ios", "mobile", "frontend", "front-end", "front end",
    "embedded", "firmware", "hardware",
]


def is_relevant_title(title: str) -> bool:
    t = title.lower().strip()
    for excl in EXCLUDE_TITLE_TERMS:
        if excl in t:
            return False
    for target in TARGET_TITLES:
        if target in t:
            return True
    if "senior" in t and ("software" in t or "engineer" in t or "developer" in t):
        return True
    return False


def make_job_id(company: str, title: str, url: str) -> str:
    raw = f"{company}|{title}|{url}"
    return hashlib.md5(raw.encode()).hexdigest()


def hours_ago(n: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=n)


def parse_iso_date(date_str: str):
    try:
        return datetime.fromisoformat(date_str.replace("Z", "+00:00"))
    except Exception:
        return None


def retry_get(url: str, retries: int = 1, retry_delay: int = 5, **kwargs):
    """GET with one retry on failure or 5xx response."""
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, **kwargs)
            if r.status_code < 500:
                return r
            if attempt < retries:
                logger.warning("HTTP %s for %s — retrying in %ss", r.status_code, url, retry_delay)
                time.sleep(retry_delay)
        except Exception as exc:
            if attempt < retries:
                logger.warning("Request error for %s: %s — retrying in %ss", url, exc, retry_delay)
                time.sleep(retry_delay)
            else:
                raise
    return r


# ─── GREENHOUSE ────────────────────────────────────────────────────────────────

def fetch_greenhouse(company: dict, hours: int = 24) -> tuple[list[dict], set]:
    slug = company["api_identifier"]
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    jobs = []

    try:
        r = retry_get(url, timeout=15, headers=HEADERS)
        if r.status_code != 200:
            return [], set()
        data = r.json()
    except Exception as e:
        logger.error("Greenhouse fetch error %s: %s", company["name"], e)
        return [], set()
    finally:
        time.sleep(RATE_SLEEP["greenhouse"])

    all_ids = {f"gh_{item.get('id')}" for item in data.get("jobs", []) if item.get("id")}

    for item in data.get("jobs", []):
        title = item.get("title", "")
        if not is_relevant_title(title):
            continue

        location = (item.get("location") or {}).get("name", "")
        if not is_us_location(location):
            continue

        import re
        content = item.get("content", "")
        description = re.sub(r"<[^>]+>", " ", content)
        description = re.sub(r"\s+", " ", description).strip()

        job_url = item.get("absolute_url", "")
        job_id = str(item.get("id", make_job_id(company["name"], title, job_url)))
        salary = extract_salary_from_text(description)

        jobs.append({
            "job_id": f"gh_{job_id}",
            "company": company["name"],
            "title": title,
            "location": location,
            "salary": salary,
            "url": job_url,
            "description": description,
            "ats": "greenhouse",
        })

    return jobs, all_ids


# ─── LEVER ─────────────────────────────────────────────────────────────────────

def fetch_lever(company: dict, hours: int = 24) -> tuple[list[dict], set]:
    slug = company["api_identifier"]
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    jobs = []

    try:
        r = retry_get(url, timeout=15, headers=HEADERS)
        if r.status_code != 200:
            return [], set()
        data = r.json()
    except Exception as e:
        logger.error("Lever fetch error %s: %s", company["name"], e)
        return [], set()
    finally:
        time.sleep(RATE_SLEEP["lever"])

    all_ids = {f"lv_{item.get('id')}" for item in data if item.get("id")}

    for item in data:
        title = item.get("text", "")
        if not is_relevant_title(title):
            continue

        location_data = item.get("categories", {})
        location = location_data.get("location", "") or item.get("workplaceType", "")
        if not is_us_location(location):
            continue

        description_parts = []
        for section in item.get("lists", []):
            description_parts.append(section.get("text", ""))
            for entry in section.get("content", ""):
                description_parts.append(entry)
        description_parts.append(item.get("descriptionBody", ""))
        description = " ".join(str(p) for p in description_parts)

        import re
        description = re.sub(r"<[^>]+>", " ", description)
        description = re.sub(r"\s+", " ", description).strip()

        job_url = item.get("hostedUrl", "")
        job_id = item.get("id", make_job_id(company["name"], title, job_url))
        salary = extract_salary_from_text(description)

        jobs.append({
            "job_id": f"lv_{job_id}",
            "company": company["name"],
            "title": title,
            "location": location,
            "salary": salary,
            "url": job_url,
            "description": description,
            "ats": "lever",
        })

    return jobs, all_ids


# ─── ASHBY ─────────────────────────────────────────────────────────────────────

def fetch_ashby(company: dict, hours: int = 24) -> tuple[list[dict], set]:
    slug = company["api_identifier"]
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
    jobs = []

    try:
        r = retry_get(url, timeout=15, headers=HEADERS)
        if r.status_code != 200:
            return [], set()
        data = r.json()
    except Exception as e:
        logger.error("Ashby fetch error %s: %s", company["name"], e)
        return [], set()
    finally:
        time.sleep(RATE_SLEEP["ashby"])

    all_ids = {f"ab_{item.get('id')}" for item in data.get("jobPostings", []) if item.get("id")}

    import re
    for item in data.get("jobPostings", []):
        title = item.get("title", "")
        if not is_relevant_title(title):
            continue

        location = item.get("locationName", "")
        if item.get("isRemote"):
            location = location or "Remote"
        if not is_us_location(location):
            continue

        description_html = item.get("descriptionHtml", "")
        description = re.sub(r"<[^>]+>", " ", description_html)
        description = re.sub(r"\s+", " ", description).strip()

        compensation = item.get("compensationTierSummary", "")
        salary = compensation or extract_salary_from_text(description)

        job_url = item.get("applyUrl", "") or item.get("jobUrl", "")
        job_id = item.get("id", make_job_id(company["name"], title, job_url))

        jobs.append({
            "job_id": f"ab_{job_id}",
            "company": company["name"],
            "title": title,
            "location": location,
            "salary": salary,
            "url": job_url,
            "description": description,
            "ats": "ashby",
        })

    return jobs, all_ids


# ─── WORKDAY ───────────────────────────────────────────────────────────────────

def fetch_workday(company: dict, hours: int = 24) -> list[dict]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning("Playwright not installed — skipping Workday for %s", company["name"])
        return []

    careers_url = company.get("careers_url", "")
    if not careers_url:
        return []

    jobs = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()

            try:
                page.goto(careers_url, timeout=30000, wait_until="networkidle")
                page.wait_for_timeout(3000)

                job_items = page.query_selector_all(
                    "[data-automation-id='jobPostingItem'], .job-listing, [class*='jobCard']"
                )

                for item in job_items[:50]:
                    try:
                        title_el = item.query_selector(
                            "[data-automation-id='jobPostingName'], .job-title, h3, h2"
                        )
                        title = title_el.inner_text().strip() if title_el else ""
                        if not title or not is_relevant_title(title):
                            continue

                        link_el = item.query_selector("a")
                        href = link_el.get_attribute("href") if link_el else ""
                        if href and not href.startswith("http"):
                            from urllib.parse import urljoin
                            href = urljoin(careers_url, href)

                        loc_el = item.query_selector("[data-automation-id='locations'], .job-location")
                        location = loc_el.inner_text().strip() if loc_el else ""

                        job_id = make_job_id(company["name"], title, href)
                        if job_exists(f"wd_{job_id}"):
                            continue

                        jobs.append({
                            "job_id": f"wd_{job_id}",
                            "company": company["name"],
                            "title": title,
                            "location": location,
                            "salary": "",
                            "url": href,
                            "description": "",
                            "ats": "workday",
                        })

                    except Exception:
                        continue

            except Exception as e:
                logger.error("Workday page error %s: %s", company["name"], e)
            finally:
                browser.close()

    except Exception as e:
        logger.error("Workday launch error %s: %s", company["name"], e)

    time.sleep(RATE_SLEEP["workday"])
    return jobs


# ─── SALARY EXTRACTION ─────────────────────────────────────────────────────────

def extract_salary_from_text(text: str) -> str:
    import re
    patterns = [
        r"\$\s*(\d{2,3}(?:,\d{3})?)\s*[-–—to]+\s*\$?\s*(\d{2,3}(?:,\d{3})?)\s*[kK]?",
        r"(\d{2,3})[kK]\s*[-–—to]+\s*(\d{2,3})[kK]",
        r"salary[:\s]+\$?([\d,]+)\s*[-–—to]+\s*\$?([\d,]+)",
    ]
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            low = m.group(1).replace(",", "")
            high = m.group(2).replace(",", "")
            if len(low) <= 3:
                low = str(int(low) * 1000)
            if len(high) <= 3:
                high = str(int(high) * 1000)
            if int(low) > 50000:
                return f"${int(low):,} – ${int(high):,}"
    return ""


# ─── MAIN SCAN ─────────────────────────────────────────────────────────────────

def run_scan(hours: int = 24, progress_callback=None,
             excluded_locations: list[str] | None = None) -> dict:
    greenhouse_cos = get_companies("greenhouse")
    lever_cos      = get_companies("lever")
    ashby_cos      = get_companies("ashby")
    workday_cos    = get_companies("workday")

    all_fetched = []
    visa_rejected = []
    location_rejected = []
    new_jobs = []

    total = len(greenhouse_cos) + len(lever_cos) + len(ashby_cos) + len(workday_cos)
    done = 0

    def _scan_company(co, fetcher, label, ats_name=None):
        nonlocal done
        if progress_callback:
            progress_callback(done, total, f"{label}: {co['name']}")
        try:
            result = fetcher(co, hours)
            if isinstance(result, tuple):
                jobs, all_ids = result
                if ats_name and all_ids:
                    delete_stale_jobs(co["name"], ats_name, all_ids)
            else:
                jobs = result
            all_fetched.extend(jobs)
        except Exception as e:
            logger.error("%s scan failed for %s: %s", label, co["name"], e)
        done += 1

    for co in greenhouse_cos:
        _scan_company(co, fetch_greenhouse, "Greenhouse", "greenhouse")

    for co in lever_cos:
        _scan_company(co, fetch_lever, "Lever", "lever")

    for co in ashby_cos:
        _scan_company(co, fetch_ashby, "Ashby", "ashby")

    for co in workday_cos:
        _scan_company(co, fetch_workday, "Workday")

    unseen = [j for j in all_fetched if not job_exists(j["job_id"])]

    for job in unseen:
        if is_excluded_location(job.get("location", ""), excluded_locations or []):
            location_rejected.append(job)
            continue
        visa = check_visa(job.get("description", ""))
        if not visa["ok"]:
            visa_rejected.append(job)
        else:
            job["visa_warn"] = visa["warn"]
            # Every company in h1b_unique_employers.csv is a known past H1B sponsor.
            # If the description didn't hard-reject, treat the job as visa-positive.
            job["visa_positive"] = True
            new_jobs.append(job)

    return {
        "total_fetched": len(all_fetched),
        "unseen": len(unseen),
        "visa_rejected": len(visa_rejected),
        "location_rejected": len(location_rejected),
        "new_jobs": new_jobs,
    }
