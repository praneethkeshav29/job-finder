import re

HARD_REJECT_PATTERNS = [
    r"no\s+visa\s+sponsorship",
    r"unable\s+to\s+sponsor",
    r"cannot\s+sponsor",
    r"will\s+not\s+sponsor",
    r"does\s+not\s+offer\s+sponsorship",
    r"do\s+not\s+offer\s+sponsorship",
    r"sponsorship\s+not\s+available",
    r"sponsorship\s+is\s+not\s+available",
    r"not\s+able\s+to\s+provide\s+sponsorship",
    r"us\s+citizens?\s+only",
    r"u\.s\.\s+citizens?\s+only",
    r"citizens?\s+or\s+permanent\s+residents?\s+only",
    r"must\s+be\s+a\s+(us|u\.s\.)\s+citizen",
    r"must\s+be\s+(us|u\.s\.)\s+citizen",
    r"green\s+card\s+(holders?\s+)?only",
    r"green\s+card\s+required",
    r"must\s+have\s+(a\s+)?green\s+card",
    r"permanent\s+residents?\s+only",
    r"requires?\s+security\s+clearance",
    r"active\s+(secret|top\s+secret|ts\/sci)\s+clearance",
    r"active\s+clearance\s+required",
    r"security\s+clearance\s+required",
    r"clearance\s+required",
    r"must\s+be\s+authorized\s+to\s+work.{0,40}without\s+(visa\s+)?sponsorship",
    r"authorized\s+to\s+work.{0,60}without\s+sponsorship",
    r"work\s+authorization\s+without\s+sponsorship",
    r"employment\s+eligibility\s+without\s+sponsorship",
    r"not\s+eligible\s+for\s+(visa\s+)?sponsorship",
    r"ineligible\s+for\s+(visa\s+)?sponsorship",
    r"no\s+h-?1b?\s+sponsorship",
    r"we\s+do\s+not\s+sponsor",
    r"we\s+do\s+not\s+provide\s+(visa\s+)?sponsorship",
    r"cannot\s+offer\s+(visa\s+)?sponsorship",
    r"(us|u\.s\.)\s+citizenship\s+required",
]

WARN_PATTERNS = [
    r"authorized\s+to\s+work\s+in\s+the\s+(us|u\.s\.)",
    r"us\s+work\s+authorization\s+required",
    r"must\s+be\s+eligible\s+to\s+work",
    r"legally\s+authorized\s+to\s+work",
    r"w-?2\s+only",
    r"no\s+corp.{0,5}to.{0,5}corp",
    r"no\s+c2c",
]

POSITIVE_PATTERNS = [
    r"visa\s+sponsorship\s+(is\s+)?(available|provided|offered)",
    r"we\s+(do\s+)?sponsor\s+(h1b|h-1b|work\s+visas?)",
    r"open\s+to\s+sponsoring",
    r"sponsorship\s+available",
    r"will\s+sponsor",
    r"h1b\s+transfer",
]


def check_visa(description: str) -> dict:
    """
    Returns:
        {
            "ok": bool,          # False = hard reject
            "warn": bool,        # True = ambiguous, show warning
            "positive": bool,    # True = explicitly sponsors
            "reason": str        # what triggered the decision
        }
    """
    if not description:
        return {"ok": True, "warn": False, "positive": False, "reason": ""}

    text = description.lower()

    for pattern in HARD_REJECT_PATTERNS:
        if re.search(pattern, text):
            match = re.search(pattern, text)
            snippet = text[max(0, match.start()-20):match.end()+20].strip()
            return {
                "ok": False,
                "warn": False,
                "positive": False,
                "reason": f"Hard reject: '{snippet}'"
            }

    for pattern in POSITIVE_PATTERNS:
        if re.search(pattern, text):
            return {
                "ok": True,
                "warn": False,
                "positive": True,
                "reason": "Explicitly sponsors visas"
            }

    for pattern in WARN_PATTERNS:
        if re.search(pattern, text):
            match = re.search(pattern, text)
            snippet = text[max(0, match.start()-20):match.end()+20].strip()
            return {
                "ok": True,
                "warn": True,
                "positive": False,
                "reason": f"Ambiguous: '{snippet}'"
            }

    return {"ok": True, "warn": False, "positive": False, "reason": ""}
