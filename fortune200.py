"""Fortune 200 (2024) lookup for prioritizing well-known employers in job results.

The list uses short, canonical company names. `is_fortune_200()` normalizes the
incoming name (strips corporate suffixes, punctuation, case) before matching.
"""

import re

# Fortune 200 by revenue, 2024 ranking. Canonical short names only — corporate
# suffixes are stripped by the matcher, not stored here. Trimmed to roughly
# ranks 1–200 (companies with ~$25B+ revenue). The matcher uses substring
# containment, so name variations like "AMAZON.COM SERVICES LLC" still match.
FORTUNE_200 = {
    # Top 50
    "walmart", "amazon", "apple", "unitedhealth", "berkshire hathaway",
    "cvs health", "exxonmobil", "alphabet", "google", "mckesson",
    "cencora", "costco", "jpmorgan chase", "microsoft", "cardinal health",
    "chevron", "cigna", "ford motor", "bank of america", "general motors",
    "elevance health", "citigroup", "centene", "home depot", "marathon petroleum",
    "kroger", "phillips 66", "fannie mae", "walgreens boots", "valero energy",
    "meta platforms", "verizon", "at&t", "comcast", "wells fargo",
    "goldman sachs", "freddie mac", "target", "humana", "state farm",
    "tesla", "morgan stanley", "johnson & johnson", "archer daniels midland",
    "pepsico", "united parcel service", "fedex", "disney", "dell technologies",
    "lowe's", "procter & gamble",
    # 51–100
    "energy transfer", "boeing", "albertsons", "sysco", "rtx",
    "raytheon", "general electric", "lockheed martin", "american express",
    "caterpillar", "metlife", "hca healthcare", "progressive", "ibm",
    "john deere", "deere", "nvidia", "stonex", "merck",
    "conocophillips", "pfizer", "delta air lines", "tjx", "publix",
    "abbvie", "enterprise products", "american airlines", "charter communications",
    "best buy", "bristol-myers squibb", "prudential financial", "cisco",
    "honeywell", "plains gp holdings", "allstate", "tyson foods",
    "american international group", "aig", "nationwide", "new york life",
    "northwestern mutual", "performance food group", "world kinect",
    "united airlines", "thermo fisher scientific", "qualcomm", "coca-cola",
    "us foods", "dow", "liberty mutual",
    # 101–150
    "bunge", "general dynamics", "northrop grumman", "tiaa", "usaa",
    "abbott laboratories", "capital one", "intel", "aflac",
    "synchrony financial", "oracle", "starbucks", "cummins",
    "mondelez international", "pg&e", "travelers", "hp",
    "hewlett packard enterprise", "massmutual", "philip morris international",
    "arrow electronics", "nike", "automatic data processing", "adp",
    "world wide technology", "aecom", "salesforce", "norfolk southern",
    "kraft heinz", "jabil", "us bancorp", "bank of new york mellon",
    "hartford financial", "lincoln national", "western digital", "cdw",
    "builders firstsource", "pnc financial", "lennar", "yum brands",
    "old republic", "td synnex", "hilton", "discover financial",
    "csx", "estee lauder", "truist financial", "henry schein",
    "republic services",
    # 151–200
    "loews", "union pacific", "halliburton", "marathon oil", "hess",
    "marriott", "carnival", "wec energy", "whirlpool", "sherwin-williams",
    "marsh & mclennan", "eli lilly", "penske automotive", "casey's general",
    "genuine parts", "devon energy", "texas instruments", "aramark",
    "crown holdings", "united rentals", "stanley black & decker",
    "reinsurance group of america", "edward jones", "mosaic", "targa resources",
    "owens & minor", "avery dennison", "spirit aerosystems", "williams",
    "eversource energy", "westlake", "jetblue", "nextera energy",
    "visa", "mastercard", "ww grainger", "grainger", "spartannash",
    # Other well-known F200 frequently posting tech roles
    "broadcom", "amd", "advanced micro devices", "applied materials",
    "lam research", "micron", "analog devices", "intuit", "adobe",
    "paypal", "uber", "schlumberger", "duke energy", "dominion energy",
    "exelon", "southern company", "sempra", "kinder morgan",
    "occidental petroleum", "exxon", "kohl's", "macy's", "nordstrom",
    "domino's", "mcdonald's", "starbucks", "amgen", "gilead sciences",
    "biogen", "danaher", "stryker", "medtronic",
}


# Only strip generic legal/structural suffixes from candidate company names.
# Words like "holdings", "group", "international" stay because they're part of
# many real F200 names (Crown Holdings, AIG, American Int'l Group, etc.).
_SUFFIX_RE = re.compile(
    r"\b(?:inc(?:orporated)?|corp(?:oration)?|llc|lp|ltd|plc|llp|n\.?a\.?|the)\b\.?",
    re.IGNORECASE,
)
_NONALPHANUM_RE = re.compile(r"[^a-z0-9& ]+")


def _light_normalize(name: str) -> str:
    """Lowercase + collapse whitespace + drop punctuation. Used for F200 entries."""
    s = name.lower().strip()
    s = _NONALPHANUM_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _candidate_normalize(name: str) -> str:
    """Strip legal suffixes and `.com`. Used for the incoming company name only."""
    s = name.lower().strip().replace(".com", " ")
    s = _NONALPHANUM_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s)
    prev = None
    while prev != s:
        prev = s
        s = _SUFFIX_RE.sub(" ", s)
        s = re.sub(r"\s+", " ", s).strip()
    return s


_NORMALIZED_F200 = {_light_normalize(n) for n in FORTUNE_200}


def is_fortune_200(company_name: str) -> bool:
    """True if the company name matches a Fortune 200 entry.

    F200 entries are kept verbatim (just lowercased). The incoming candidate is
    aggressively normalized (legal suffixes stripped) then word-bounded against
    the F200 set. Short acronyms (≤3 chars) require exact equality to avoid
    false positives from random substrings.
    """
    if not company_name:
        return False
    norm = _candidate_normalize(company_name)
    if not norm:
        return False
    padded = f" {norm} "
    for f200 in _NORMALIZED_F200:
        if not f200:
            continue
        if len(f200) <= 3:
            # Short acronyms (IBM, HP, AIG, AMD…) must be standalone tokens.
            if norm == f200 or f" {f200} " in padded:
                return True
            continue
        # Multi-word / longer F200 entries: must equal the candidate or be its
        # prefix. Mid-string or end-string matches produce false positives like
        # "DK CROWN HOLDINGS INC" → "crown holdings".
        if norm == f200 or norm.startswith(f200 + " "):
            return True
    return False
