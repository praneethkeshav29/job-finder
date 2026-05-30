import sqlite3
import json
from datetime import datetime

DB_PATH = "job_tracker.db"


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _add_column_if_missing(cursor, table, col, col_type):
    cols = [row[1] for row in cursor.execute(f"PRAGMA table_info({table})").fetchall()]
    if col not in cols:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")


def init_db():
    conn = get_conn()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS companies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            ats TEXT,
            careers_url TEXT,
            api_identifier TEXT,
            detected_at TEXT,
            active INTEGER DEFAULT 1
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT UNIQUE NOT NULL,
            company TEXT NOT NULL,
            title TEXT NOT NULL,
            location TEXT,
            salary TEXT,
            url TEXT NOT NULL,
            description TEXT,
            ats TEXT,
            relevance_score INTEGER,
            visa_ok INTEGER DEFAULT 1,
            visa_warn INTEGER DEFAULT 0,
            visa_positive INTEGER DEFAULT 0,
            status TEXT DEFAULT 'new',
            resume_path TEXT,
            matched_keywords TEXT,
            missing_keywords TEXT,
            notes TEXT,
            found_at TEXT,
            applied_at TEXT
        )
    """)

    # Migrate existing DBs that predate these columns
    for col, col_type in [
        ("visa_warn",     "INTEGER DEFAULT 0"),
        ("visa_positive", "INTEGER DEFAULT 0"),
        ("notes",         "TEXT"),
    ]:
        _add_column_if_missing(c, "jobs", col, col_type)

    c.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS scan_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scanned_at TEXT,
            total_fetched INTEGER,
            visa_rejected INTEGER,
            low_score INTEGER,
            new_jobs INTEGER
        )
    """)

    conn.commit()
    conn.close()


def save_companies(companies: list[dict]):
    conn = get_conn()
    c = conn.cursor()
    for co in companies:
        c.execute("""
            INSERT INTO companies (name, ats, careers_url, api_identifier, detected_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                ats=excluded.ats,
                careers_url=excluded.careers_url,
                api_identifier=excluded.api_identifier,
                detected_at=excluded.detected_at
        """, (
            co.get("name"), co.get("ats"), co.get("careers_url"),
            co.get("api_identifier"), datetime.utcnow().isoformat()
        ))
    conn.commit()
    conn.close()


def get_companies(ats_filter=None):
    conn = get_conn()
    c = conn.cursor()
    if ats_filter:
        rows = c.execute(
            "SELECT * FROM companies WHERE ats=? AND active=1", (ats_filter,)
        ).fetchall()
    else:
        rows = c.execute("SELECT * FROM companies WHERE active=1").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def job_exists(job_id: str) -> bool:
    conn = get_conn()
    c = conn.cursor()
    row = c.execute("SELECT id FROM jobs WHERE job_id=?", (job_id,)).fetchone()
    conn.close()
    return row is not None


def delete_stale_jobs(company: str, ats: str, current_ids: set):
    """Delete new/skipped jobs for a company that the API no longer returns."""
    conn = get_conn()
    c = conn.cursor()
    rows = c.execute(
        "SELECT job_id FROM jobs WHERE company=? AND ats=? AND status IN ('new','skipped')",
        (company, ats)
    ).fetchall()
    stale = [r["job_id"] for r in rows if r["job_id"] not in current_ids]
    for jid in stale:
        c.execute("DELETE FROM jobs WHERE job_id=?", (jid,))
    conn.commit()
    conn.close()
    return len(stale)


def get_job_resume_path(job_id: str):
    """Returns the existing tailored resume path for a job, or None."""
    conn = get_conn()
    c = conn.cursor()
    row = c.execute("SELECT resume_path FROM jobs WHERE job_id=?", (job_id,)).fetchone()
    conn.close()
    if row and row["resume_path"]:
        return row["resume_path"]
    return None


def save_job(job: dict):
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
        INSERT OR IGNORE INTO jobs
        (job_id, company, title, location, salary, url, description, ats,
         relevance_score, visa_ok, visa_warn, visa_positive, status, resume_path,
         matched_keywords, missing_keywords, found_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        job.get("job_id"), job.get("company"), job.get("title"),
        job.get("location"), job.get("salary"), job.get("url"),
        job.get("description"), job.get("ats"),
        job.get("relevance_score"),
        1 if job.get("visa_ok", True) else 0,
        1 if job.get("visa_warn", False) else 0,
        1 if job.get("visa_positive", False) else 0,
        job.get("status", "new"), job.get("resume_path"),
        json.dumps(job.get("matched_keywords", [])),
        json.dumps(job.get("missing_keywords", [])),
        datetime.utcnow().isoformat()
    ))
    conn.commit()
    conn.close()


def get_jobs(status_filter=None, visa_only=False):
    conn = get_conn()
    c = conn.cursor()

    base = "SELECT * FROM jobs"
    conditions = []
    params = []

    if status_filter and status_filter != "all":
        conditions.append("status=?")
        params.append(status_filter)
    else:
        conditions.append("status != 'rejected'")

    if visa_only:
        conditions.append("visa_positive=1")

    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    rows = c.execute(
        base + where + " ORDER BY relevance_score DESC, found_at DESC",
        params
    ).fetchall()
    conn.close()

    from fortune200 import is_fortune_200

    jobs = []
    for r in rows:
        j = dict(r)
        j["matched_keywords"] = json.loads(j.get("matched_keywords") or "[]")
        j["missing_keywords"] = json.loads(j.get("missing_keywords") or "[]")
        j["visa_warn"] = bool(j.get("visa_warn", 0))
        j["visa_positive"] = bool(j.get("visa_positive", 0))
        j["is_fortune_200"] = is_fortune_200(j.get("company", ""))
        jobs.append(j)

    # Fortune 200 first; within each group preserve the SQL order
    # (relevance_score DESC, found_at DESC).
    jobs.sort(key=lambda j: 0 if j["is_fortune_200"] else 1)
    return jobs


def update_job_status(job_id: str, status: str):
    conn = get_conn()
    c = conn.cursor()
    applied_at = datetime.utcnow().isoformat() if status == "applied" else None
    c.execute(
        "UPDATE jobs SET status=?, applied_at=? WHERE job_id=?",
        (status, applied_at, job_id)
    )
    conn.commit()
    conn.close()


def update_job_notes(job_id: str, notes: str):
    conn = get_conn()
    c = conn.cursor()
    c.execute("UPDATE jobs SET notes=? WHERE job_id=?", (notes, job_id))
    conn.commit()
    conn.close()


def update_job_resume(job_id: str, resume_path: str, matched: list, missing: list):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "UPDATE jobs SET resume_path=?, matched_keywords=?, missing_keywords=? WHERE job_id=?",
        (resume_path, json.dumps(matched), json.dumps(missing), job_id)
    )
    conn.commit()
    conn.close()


def save_setting(key: str, value: str):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value)
    )
    conn.commit()
    conn.close()


def get_setting(key: str, default=None):
    conn = get_conn()
    c = conn.cursor()
    row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def log_scan(total_fetched, visa_rejected, low_score, new_jobs):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "INSERT INTO scan_log (scanned_at, total_fetched, visa_rejected, low_score, new_jobs) VALUES (?, ?, ?, ?, ?)",
        (datetime.utcnow().isoformat(), total_fetched, visa_rejected, low_score, new_jobs)
    )
    conn.commit()
    conn.close()


def get_stats():
    conn = get_conn()
    c = conn.cursor()
    stats = {
        "total":   c.execute("SELECT COUNT(*) FROM jobs WHERE status != 'rejected' AND visa_positive=1").fetchone()[0],
        "new":     c.execute("SELECT COUNT(*) FROM jobs WHERE status='new'     AND visa_positive=1").fetchone()[0],
        "applied": c.execute("SELECT COUNT(*) FROM jobs WHERE status='applied' AND visa_positive=1").fetchone()[0],
        "skipped": c.execute("SELECT COUNT(*) FROM jobs WHERE status='skipped' AND visa_positive=1").fetchone()[0],
        "companies_classified": c.execute("SELECT COUNT(*) FROM companies WHERE ats IS NOT NULL").fetchone()[0],
        "companies_total": c.execute("SELECT COUNT(*) FROM companies").fetchone()[0],
    }
    conn.close()
    return stats
