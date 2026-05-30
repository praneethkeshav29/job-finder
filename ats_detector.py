import requests
import re
import time
import logging
from bs4 import BeautifulSoup
from database import save_companies, get_conn

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

ATS_URL_PATTERNS = [
    ("greenhouse", r"boards\.greenhouse\.io/([a-z0-9_-]+)"),
    ("greenhouse", r"greenhouse\.io/([a-z0-9_-]+)"),
    ("lever",      r"jobs\.lever\.co/([a-z0-9_-]+)"),
    ("ashby",      r"jobs\.ashbyhq\.com/([a-z0-9_-]+)"),
    ("workday",    r"([a-z0-9_-]+)\.wd\d+\.myworkdayjobs\.com"),
    ("workday",    r"myworkdayjobs\.com/([a-z0-9_-]+)"),
    ("icims",      r"careers\.icims\.com/jobs/\d+/([a-z0-9_-]+)"),
    ("icims",      r"([a-z0-9_-]+)\.icims\.com"),
    ("smartrecruiters", r"careers\.smartrecruiters\.com/([a-z0-9_-]+)"),
    ("taleo",      r"([a-z0-9_-]+)\.taleo\.net"),
    ("brassring",  r"brassring\.com.+wkey=([a-z0-9_-]+)"),
    ("jazz",       r"([a-z0-9_-]+)\.applytojob\.com"),
    ("rippling",   r"ats\.rippling\.com/([a-z0-9_-]+)"),
    ("jobvite",    r"jobs\.jobvite\.com/([a-z0-9_-]+)"),
]

GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
LEVER_API      = "https://api.lever.co/v0/postings/{slug}?mode=json"
ASHBY_API      = "https://api.ashbyhq.com/posting-api/job-board/{slug}"

COMMON_CAREER_URL_TEMPLATES = [
    "https://careers.{domain}.com",
    "https://jobs.{domain}.com",
    "https://www.{domain}.com/careers",
    "https://www.{domain}.com/jobs",
    "https://{domain}.com/careers",
    "https://{domain}.com/jobs",
    "https://hiring.{domain}.com",
]


_LEGAL_SUFFIX = re.compile(
    r'\s+(inc\.?|incorporated|llc\.?|l\.l\.c\.?|corp\.?|corporation|ltd\.?|limited'
    r'|co\.?|company|group|holdings?|technologies?|tech|solutions?|services?|systems?'
    r'|international|global|worldwide|usa|u\.s\.a\.?|us|america|americas)\.?$',
    re.IGNORECASE
)


def _clean_name(name: str) -> str:
    """Iteratively strip trailing legal suffixes."""
    s = name.strip()
    prev = None
    while s != prev:
        prev = s
        s = _LEGAL_SUFFIX.sub('', s).strip().rstrip('.,')
    return s


def _slugify(s: str) -> str:
    return re.sub(r'[^a-z0-9]', '', s.lower())


def get_slug_candidates(name: str) -> list[str]:
    seen, out = set(), []

    def add(s):
        s = _slugify(s)
        if s and len(s) >= 2 and s not in seen:
            seen.add(s)
            out.append(s)

    # 1. Raw name
    add(name)
    # 2. Name with legal suffixes stripped
    clean = _clean_name(name)
    add(clean)
    # 3. Strip trailing TLD (.com / .net / .io etc.)
    no_tld = re.sub(r'\.(com|net|org|io|co|us)$', '', clean, flags=re.IGNORECASE).strip()
    add(no_tld)
    # 4. First word only for domain-style names like "AMAZON.COM" → "amazon"
    #    Only when clean name has exactly one word after TLD stripping
    if '.' in clean and len(no_tld.split()) == 1 and len(_slugify(no_tld)) >= 4:
        add(no_tld.split()[0])

    return out


# legacy alias kept for try_common_career_urls domain building
def slugify_company(name: str) -> str:
    return _slugify(_clean_name(name))


def detect_ats_from_url(url: str) -> tuple[str, str]:
    for ats, pattern in ATS_URL_PATTERNS:
        m = re.search(pattern, url, re.IGNORECASE)
        if m:
            return ats, m.group(1)
    return None, None


def try_greenhouse_direct(company_name: str) -> tuple[str, str]:
    for candidate in get_slug_candidates(company_name):
        try:
            r = requests.get(GREENHOUSE_API.format(slug=candidate), timeout=8, headers=HEADERS)
            if r.status_code == 200 and r.json().get("jobs"):
                return "greenhouse", candidate
        except Exception:
            pass
        time.sleep(0.3)
    return None, None


def try_lever_direct(company_name: str) -> tuple[str, str]:
    for candidate in get_slug_candidates(company_name):
        try:
            r = requests.get(LEVER_API.format(slug=candidate), timeout=8, headers=HEADERS)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list) and len(data) > 0:
                    return "lever", candidate
        except Exception:
            pass
        time.sleep(0.3)
    return None, None


def try_ashby_direct(company_name: str) -> tuple[str, str]:
    for candidate in get_slug_candidates(company_name):
        try:
            r = requests.get(ASHBY_API.format(slug=candidate), timeout=8, headers=HEADERS)
            if r.status_code == 200 and r.json().get("jobPostings"):
                return "ashby", candidate
        except Exception:
            pass
        time.sleep(0.3)
    return None, None


def try_common_career_urls(company_name: str) -> tuple[str, str, str]:
    """
    Tries common career URL patterns before falling back to Google search.
    Returns (ats, api_identifier, careers_url) or (None, None, None).
    """
    clean = re.sub(r"\s+(inc|llc|corp|ltd|co)\.?$", "", company_name, flags=re.IGNORECASE).strip()
    domain = re.sub(r"[^a-z0-9]", "", clean.lower())

    for template in COMMON_CAREER_URL_TEMPLATES:
        url = template.format(domain=domain)
        try:
            r = requests.get(url, timeout=8, headers=HEADERS, allow_redirects=True)
            if r.status_code not in (200, 301, 302):
                continue
            final_url = r.url
            # Check final URL for ATS patterns
            ats, identifier = detect_ats_from_url(final_url)
            if ats:
                return ats, identifier, final_url
            # Check page content for ATS links
            ats, identifier = detect_ats_from_url(r.text[:8000])
            if ats:
                return ats, identifier, url
        except Exception:
            pass
        time.sleep(0.2)

    return None, None, None


def detect_from_careers_page(company_name: str) -> tuple[str, str, str]:
    """Google search fallback. Returns (ats, api_identifier, careers_url)."""
    query = f"{company_name} careers jobs software engineer"
    try:
        search_url = f"https://www.google.com/search?q={requests.utils.quote(query)}"
        r = requests.get(search_url, timeout=10, headers=HEADERS)
        soup = BeautifulSoup(r.text, "html.parser")

        links = []
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "/url?q=" in href:
                actual = href.split("/url?q=")[1].split("&")[0]
                links.append(actual)

        for link in links[:10]:
            ats, identifier = detect_ats_from_url(link)
            if ats:
                return ats, identifier, link

            if "career" in link.lower() or "job" in link.lower():
                try:
                    r2 = requests.get(link, timeout=8, headers=HEADERS, allow_redirects=True)
                    final_url = r2.url
                    ats, identifier = detect_ats_from_url(final_url)
                    if ats:
                        return ats, identifier, final_url
                    ats, identifier = detect_ats_from_url(r2.text[:5000])
                    if ats:
                        return ats, identifier, link
                except Exception:
                    pass

    except Exception as e:
        logger.warning("Google search failed for %s: %s", company_name, e)

    return None, None, None


def classify_companies(company_names: list[str], progress_callback=None) -> list[dict]:
    """
    Classifies each company by ATS. Saves to DB as it goes so progress survives crashes.
    Order: Greenhouse API → Lever API → Ashby API → common URL patterns → Google search.
    """
    results = []
    total = len(company_names)

    for i, name in enumerate(company_names):
        if progress_callback:
            progress_callback(i, total, name)

        result = {
            "name": name,
            "ats": None,
            "careers_url": None,
            "api_identifier": None,
        }

        # 1. Greenhouse API (no scraping)
        ats, identifier = try_greenhouse_direct(name)
        if ats:
            result.update({"ats": ats, "api_identifier": identifier,
                           "careers_url": f"https://boards.greenhouse.io/{identifier}"})
            results.append(result)
            save_companies([result])
            continue

        # 2. Lever API (no scraping)
        ats, identifier = try_lever_direct(name)
        if ats:
            result.update({"ats": ats, "api_identifier": identifier,
                           "careers_url": f"https://jobs.lever.co/{identifier}"})
            results.append(result)
            save_companies([result])
            continue

        # 3. Ashby API (no scraping)
        ats, identifier = try_ashby_direct(name)
        if ats:
            result.update({"ats": ats, "api_identifier": identifier,
                           "careers_url": f"https://jobs.ashbyhq.com/{identifier}"})
            results.append(result)
            save_companies([result])
            continue

        # 4. Common career URL patterns (before Google)
        ats, identifier, careers_url = try_common_career_urls(name)
        if ats:
            result.update({"ats": ats, "api_identifier": identifier, "careers_url": careers_url})
            results.append(result)
            save_companies([result])
            time.sleep(0.5)
            continue

        # 5. Google search fallback
        ats, identifier, careers_url = detect_from_careers_page(name)
        if ats:
            result.update({"ats": ats, "api_identifier": identifier, "careers_url": careers_url})

        results.append(result)
        save_companies([result])
        time.sleep(1.0)

    return results


def load_companies_from_txt(filepath: str) -> list[str]:
    with open(filepath, "r") as f:
        lines = [l.strip() for l in f.readlines() if l.strip()]
    return lines
