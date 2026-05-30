import os
import re
import json
import logging
from pathlib import Path
from anthropic import Anthropic
from docx import Document
from docx.shared import Pt
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, HRFlowable, KeepTogether
)
from database import update_job_resume, get_job_resume_path, save_job

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

RESUMES_DIR = Path("resumes")
RESUMES_DIR.mkdir(exist_ok=True)


def _get_client() -> Anthropic:
    """Always construct with the current env var so hot-swapping the key works."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise EnvironmentError("ANTHROPIC_API_KEY not set")
    return Anthropic(api_key=api_key)


_CID_RE = re.compile(r"\(cid:\d+\)")
_ICON_GLYPH_RE = re.compile(r"(?<=\s)[#+§¶†‡](?=\s)")


def _clean_extracted_text(text: str) -> str:
    """Strip artifacts from PDF text extraction (icon-font glyphs from
    FontAwesome-style icons that pdfplumber can't map to characters)."""
    text = _CID_RE.sub("", text)
    text = _ICON_GLYPH_RE.sub("·", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    return text.strip()


def read_resume_text(path: str) -> str:
    if path.lower().endswith(".pdf"):
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            raw = "\n".join(
                page.extract_text() or "" for page in pdf.pages
            )
        return _clean_extracted_text(raw)
    doc = Document(path)
    return "\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())


def extract_keywords(job_description: str, resume_text: str) -> dict:
    prompt = f"""You are an ATS keyword analyzer.

JOB DESCRIPTION:
{job_description[:3000]}

RESUME:
{resume_text[:2000]}

Extract the most important technical keywords and skills from the job description.
Then check which ones appear in the resume and which are missing.

Return ONLY a JSON object with this exact structure:
{{
  "matched": ["keyword1", "keyword2"],
  "missing": ["keyword3", "keyword4"]
}}

Only include keywords that are genuinely technical skills, tools, languages, or frameworks.
Maximum 8 matched and 8 missing keywords. No explanations, just JSON."""

    response = _get_client().messages.create(
        model="claude-sonnet-4-6",
        max_tokens=500,
        messages=[{"role": "user", "content": prompt}]
    )

    try:
        text = response.content[0].text.strip()
        text = re.sub(r"```json|```", "", text).strip()
        data = json.loads(text)
        return {
            "matched": data.get("matched", [])[:8],
            "missing": data.get("missing", [])[:8],
        }
    except Exception:
        return {"matched": [], "missing": []}



def tailor_resume(base_resume_path: str, job: dict) -> tuple[str, list, list]:
    """
    Tailors resume for a specific job. Skips if already done.
    Returns (output_path, matched_keywords, missing_keywords)
    """
    job_id = job.get("job_id", "job")
    company = job.get("company", "company")
    title = job.get("title", "role")
    job_description = job.get("description", "")

    # Skip if tailored resume already exists for this job
    existing_path = get_job_resume_path(job_id)
    if existing_path and os.path.exists(existing_path):
        logger.info("Tailored resume already exists for %s — skipping", job_id)
        from database import get_conn
        import json as _json
        conn = get_conn()
        row = conn.execute(
            "SELECT matched_keywords, missing_keywords FROM jobs WHERE job_id=?",
            (job_id,)
        ).fetchone()
        conn.close()
        if row:
            matched = _json.loads(row["matched_keywords"] or "[]")
            missing = _json.loads(row["missing_keywords"] or "[]")
            return existing_path, matched, missing
        return existing_path, [], []

    resume_text = read_resume_text(base_resume_path)
    keywords = extract_keywords(job_description, resume_text)

    if not job_description:
        import shutil
        safe_company = re.sub(r"[^a-zA-Z0-9]", "_", company)[:20]
        # No JD to tailor against — just copy base resume, preserving its extension.
        ext = Path(base_resume_path).suffix or ".pdf"
        output_path = RESUMES_DIR / f"resume_{safe_company}{ext}"
        shutil.copy(base_resume_path, output_path)
        update_job_resume(job_id, str(output_path), [], [])
        return str(output_path), [], []

    prompt = f"""You are an expert resume writer specializing in ATS optimization.

ORIGINAL RESUME:
{resume_text}

JOB DESCRIPTION:
{job_description[:3000]}

COMPANY: {company}
ROLE: {title}

MISSING KEYWORDS FROM JD (try to naturally incorporate these if genuinely applicable):
{', '.join(keywords['missing'])}

Rewrite the resume to:
1. Mirror the exact language and terminology used in the job description
2. Naturally incorporate missing keywords where genuinely applicable to the candidate's experience
3. Reorder bullet points so the most relevant experience appears first
4. Keep all factual information — never invent experience or skills
5. Maintain the same overall structure (sections, companies, dates)
6. Keep it concise — do not add padding

Return the full rewritten resume text, preserving section headers with "##" prefix.
Example: ## Experience, ## Skills, ## Education

Return ONLY the resume text, no commentary."""

    response = _get_client().messages.create(
        model="claude-sonnet-4-6",
        max_tokens=2000,
        messages=[{"role": "user", "content": prompt}]
    )
    tailored_text = response.content[0].text.strip()

    safe_company = re.sub(r"[^a-zA-Z0-9]", "_", company)[:20]
    safe_title = re.sub(r"[^a-zA-Z0-9]", "_", title)[:20]
    output_path = RESUMES_DIR / f"resume_{safe_company}_{safe_title}.pdf"

    write_tailored_pdf(tailored_text, str(output_path))

    update_job_resume(job_id, str(output_path), keywords["matched"], keywords["missing"])
    return str(output_path), keywords["matched"], keywords["missing"]


def _pdf_styles():
    """ATS-friendly single-column resume styles."""
    name = ParagraphStyle(
        "Name", fontName="Helvetica-Bold", fontSize=20, leading=24,
        alignment=TA_CENTER, spaceAfter=2,
    )
    contact = ParagraphStyle(
        "Contact", fontName="Helvetica", fontSize=10, leading=13,
        alignment=TA_CENTER, textColor=HexColor("#444444"), spaceAfter=8,
    )
    section = ParagraphStyle(
        "Section", fontName="Helvetica-Bold", fontSize=11, leading=14,
        alignment=TA_LEFT, textColor=HexColor("#1a1a1a"),
        spaceBefore=10, spaceAfter=2,
    )
    role = ParagraphStyle(
        "Role", fontName="Helvetica", fontSize=10.5, leading=14,
        alignment=TA_LEFT, spaceBefore=6, spaceAfter=1,
    )
    body = ParagraphStyle(
        "Body", fontName="Helvetica", fontSize=10, leading=13.5,
        alignment=TA_LEFT, spaceAfter=2,
    )
    bullet = ParagraphStyle(
        "Bullet", fontName="Helvetica", fontSize=10, leading=13.5,
        alignment=TA_LEFT, leftIndent=14, firstLineIndent=-10,
        spaceAfter=1, bulletIndent=2,
    )
    return {"name": name, "contact": contact, "section": section,
            "role": role, "body": body, "bullet": bullet}


def _escape(text: str) -> str:
    return (text.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;"))


def _md_inline(text: str) -> str:
    """Escape XML, then convert **bold** → <b>...</b> and *italic* → <i>...</i>.
    Order matters: handle ** before * so single-asterisk regex doesn't eat
    the boundary asterisks of bold spans."""
    text = _escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", text)
    return text


_BULLET_RE = re.compile(r"^([-•]|\*(?!\*))\s+(.*)$")


def write_tailored_pdf(tailored_text: str, output_path: str):
    """Render the LLM-tailored resume text into a clean one-column PDF.

    Expected text shape (LLM is prompted to produce this):
        Line 1: candidate name
        Lines 2..N (before first '## '): contact info (email, phone, links)
        Then sections starting with '## Section Name', followed by body lines.
        Lines starting with '- ', '* ', or '• ' render as bullets.
        Lines wrapped entirely in **...** render as a role/sub-heading.
    """
    styles = _pdf_styles()
    doc = SimpleDocTemplate(
        output_path, pagesize=LETTER,
        leftMargin=0.6 * inch, rightMargin=0.6 * inch,
        topMargin=0.5 * inch, bottomMargin=0.5 * inch,
        title="Resume",
    )

    raw_lines = [ln.rstrip() for ln in tailored_text.split("\n")]
    lines = [ln for ln in raw_lines if ln.strip()]
    if not lines:
        raise ValueError("Empty resume text")

    flow = []
    flow.append(Paragraph(_md_inline(lines[0].lstrip("# ").strip()), styles["name"]))
    i = 1
    contact_lines = []
    while i < len(lines) and not lines[i].lstrip().startswith("##"):
        contact_lines.append(_md_inline(lines[i].strip()))
        i += 1
    if contact_lines:
        flow.append(Paragraph(" · ".join(contact_lines), styles["contact"]))

    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("##"):
            header = line.lstrip("# ").strip().upper()
            flow.append(Paragraph(_escape(header), styles["section"]))
            flow.append(HRFlowable(
                width="100%", thickness=0.6,
                color=HexColor("#999999"), spaceBefore=0, spaceAfter=4,
            ))
            i += 1
            continue

        m = _BULLET_RE.match(line)
        if m:
            flow.append(Paragraph(f"• {_md_inline(m.group(2))}", styles["bullet"]))
            i += 1
            continue

        # Lines wrapped entirely in **...** → role/sub-heading
        if line.startswith("**") and line.endswith("**") and len(line) > 4:
            flow.append(Paragraph(_md_inline(line), styles["role"]))
            i += 1
            continue

        flow.append(Paragraph(_md_inline(line), styles["body"]))
        i += 1

    doc.build(flow)


def score_relevance(job_description: str, resume_text: str) -> int:
    prompt = f"""Score this job's relevance for a senior software engineer candidate.

JOB DESCRIPTION (first 1500 chars):
{job_description[:1500]}

CANDIDATE RESUME SUMMARY (first 800 chars):
{resume_text[:800]}

Score from 0 to 100 based on skill alignment between the resume and the job:
- 90-100: Excellent match, strong skill alignment
- 70-89: Good match, most skills align
- 50-69: Partial match, some relevant skills
- Below 50: Poor match

Return ONLY a single integer score, nothing else."""

    try:
        response = _get_client().messages.create(
            model="claude-sonnet-4-6",
            max_tokens=10,
            messages=[{"role": "user", "content": prompt}]
        )
        score_text = response.content[0].text.strip()
        score = int(re.search(r"\d+", score_text).group())
        return min(100, max(0, score))
    except Exception as e:
        logger.error("Scoring error: %s", e)
        return 50


def process_new_jobs(new_jobs: list[dict], base_resume_path: str,
                     score_threshold: int = 60,
                     progress_callback=None) -> tuple[list, list]:
    if not os.path.exists(base_resume_path):
        raise FileNotFoundError(f"Base resume not found: {base_resume_path}")

    resume_text = read_resume_text(base_resume_path)
    qualified = []
    low_score = []
    total = len(new_jobs)

    for i, job in enumerate(new_jobs):
        if progress_callback:
            progress_callback(i, total, f"Scoring: {job['company']} — {job['title']}")

        try:
            score = score_relevance(job.get("description", ""), resume_text)
        except Exception as e:
            logger.error("Score error for %s: %s", job.get("company"), e)
            score = 50
        job["relevance_score"] = score

        if score >= score_threshold:
            job["status"] = "new"
            save_job(job)
            qualified.append(job)
        else:
            job["status"] = "rejected"
            save_job(job)
            low_score.append(job)

    return qualified, low_score
