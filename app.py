import streamlit as st
import os
import subprocess
import platform
import json
import time
import threading
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

from database import (
    init_db, get_jobs, get_stats, update_job_status, update_job_notes,
    save_job, log_scan, get_setting, save_setting
)

st.set_page_config(
    page_title="Job Tracker",
    page_icon="💼",
    layout="wide",
    initial_sidebar_state="expanded"
)

init_db()


# ─── HELPERS ───────────────────────────────────────────────────────────────────

def _run_scan_thread(hours, resume_path, prefs, score_threshold, state):
    """Background thread: runs scan + tailor, writes progress into shared state dict."""
    try:
        from scraper import run_scan
        from tailor import process_new_jobs
        from database import log_scan

        def scrape_cb(done, total, msg):
            state["pct"] = int(done / max(total, 1) * 50)
            state["msg"] = f"Scanning: {msg}"

        scan_result = run_scan(
            hours=hours,
            progress_callback=scrape_cb,
            excluded_locations=prefs.get("excluded_locations", []),
        )
        new_jobs = scan_result["new_jobs"]
        state["msg"] = (
            f"Fetched {scan_result['total_fetched']} · "
            f"{scan_result.get('location_rejected', 0)} location-rejected · "
            f"{scan_result['visa_rejected']} visa-rejected · "
            f"{len(new_jobs)} to score"
        )

        def tailor_cb(done, total, msg):
            state["pct"] = 50 + int(done / max(total, 1) * 50)
            state["saved"] = state.get("saved", 0) + 1
            state["msg"] = f"Scoring {done}/{total} — {state.get('saved', 0)} saved · {msg}"

        qualified, low_score = process_new_jobs(
            new_jobs, resume_path,
            score_threshold=score_threshold,
            progress_callback=tailor_cb
        )
        log_scan(
            scan_result["total_fetched"], scan_result["visa_rejected"],
            len(low_score), len(qualified)
        )
        state["pct"] = 100
        state["msg"] = f"✅ Done! {len(qualified)} jobs added"
        state["done"] = True
    except Exception as e:
        state["pct"] = 100
        state["msg"] = f"❌ Scan error: {e}"
        state["done"] = True


def open_job_and_resume(job: dict):
    """Opens job URL in browser and resume file in OS viewer."""
    url = job.get("url", "")
    resume = job.get("resume_path", "")

    if url:
        import webbrowser
        webbrowser.open(url)

    if resume and os.path.exists(resume):
        try:
            if platform.system() == "Darwin":
                subprocess.run(["open", resume])
            elif platform.system() == "Windows":
                os.startfile(resume)
            else:
                subprocess.run(["xdg-open", resume])
        except Exception as e:
            st.warning(f"Could not open resume file: {e}")


# ─── SIDEBAR ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("### ⚙️ Settings")

    api_key = st.text_input(
        "Anthropic API key",
        value=os.getenv("ANTHROPIC_API_KEY", ""),
        type="password",
        help="Get yours at console.anthropic.com"
    )
    if api_key:
        os.environ["ANTHROPIC_API_KEY"] = api_key

    st.markdown("---")

    st.markdown("**Your resume**")
    uploaded_resume = st.file_uploader("Upload base resume (.pdf or .docx)", type=["pdf", "docx"])
    if uploaded_resume:
        ext = uploaded_resume.name.rsplit(".", 1)[-1].lower()
        resume_path = f"base_resume.{ext}"
        with open(resume_path, "wb") as f:
            f.write(uploaded_resume.read())
        save_setting("resume_path", resume_path)
        st.success("Resume saved!")

    resume_path = get_setting("resume_path", "base_resume.docx")
    if os.path.exists(resume_path):
        st.caption(f"Active: {resume_path}")
    else:
        st.warning("No resume uploaded yet")

    st.markdown("---")
    st.markdown("**Job preferences**")

    score_threshold = st.slider(
        "Min relevance score",
        min_value=40, max_value=95, value=int(get_setting("score_threshold", "65")),
        help="Jobs below this score are auto-hidden"
    )
    save_setting("score_threshold", str(score_threshold))

    excluded_locations = st.text_area(
        "Exclude locations (one per line — full name or 2-letter state)",
        value=get_setting("excluded_locations", "California\nCA\nNew York\nNY"),
        height=100,
        help="Jobs whose location matches any of these are dropped before scoring."
    )
    save_setting("excluded_locations", excluded_locations)


# ─── TABS ──────────────────────────────────────────────────────────────────────

tab_dashboard, tab_setup, tab_log = st.tabs(["Dashboard", "Setup", "Activity log"])


# ─── DASHBOARD TAB ─────────────────────────────────────────────────────────────

with tab_dashboard:
    stats = get_stats()

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("New jobs", stats["new"])
    col2.metric("Applied", stats["applied"])
    col3.metric("Skipped", stats["skipped"])
    col4.metric("Total seen", stats["total"])
    col5.metric("Companies scanned", f"{stats['companies_classified']} / {stats['companies_total']}")

    st.markdown("---")

    bcol1, bcol2, bcol3 = st.columns([2, 2, 6])
    with bcol1:
        scan_hours = st.selectbox(
            "Scan window", [24, 48, 72], index=0,
            format_func=lambda x: f"Last {x}h",
            help="Only affects Workday scraping. Greenhouse/Lever/Ashby APIs always return all currently open jobs."
        )
    with bcol2:
        run_scan_btn = st.button("🔍 Scan for new jobs", type="primary", use_container_width=True)

    # ── Scan state (persists across reruns via session_state) ──────────────────
    if "scan_state" not in st.session_state:
        st.session_state["scan_state"] = {"pct": 0, "msg": "", "done": True, "saved": 0}

    scan_state = st.session_state["scan_state"]
    scan_running = not scan_state.get("done", True)

    if run_scan_btn:
        if not os.path.exists(resume_path):
            st.error("Upload your resume in Settings first.")
        elif not os.getenv("ANTHROPIC_API_KEY"):
            st.error("Add your Anthropic API key in Settings first.")
        elif scan_running:
            st.warning("A scan is already running.")
        else:
            prefs = {
                "excluded_locations": [l.strip() for l in excluded_locations.split("\n") if l.strip()],
            }
            new_state = {"pct": 0, "msg": "Starting...", "done": False, "saved": 0}
            st.session_state["scan_state"] = new_state
            threading.Thread(
                target=_run_scan_thread,
                args=(scan_hours, resume_path, prefs, score_threshold, new_state),
                daemon=True
            ).start()
            st.rerun()

    @st.fragment(run_every=2)
    def _render_scan_progress():
        state = st.session_state.get("scan_state", {"done": True})
        is_running = not state.get("done", True)

        if is_running:
            st.progress(state["pct"], text=state["msg"])
            st.caption("💡 Scan running — Apply/Skip buttons work normally. New jobs will appear once the scan finishes.")
            st.session_state["_scan_was_running"] = True
        else:
            if st.session_state.get("_scan_was_running"):
                st.session_state["_scan_was_running"] = False
                st.rerun()
            if state.get("pct") == 100 and state.get("msg"):
                if state["msg"].startswith("❌"):
                    st.error(state["msg"])
                else:
                    st.success(state["msg"])

    _render_scan_progress()

    st.markdown("---")

    # ── Filters ────────────────────────────────────────────────────────────────
    filter_row = st.columns([3, 7])
    with filter_row[0]:
        status_filter = st.radio(
            "Show",
            ["new", "applied", "skipped", "all"],
            horizontal=True,
            label_visibility="collapsed"
        )
    with filter_row[1]:
        st.caption("🛂 Visa sponsors only — always on (H1B mode)")

    jobs = get_jobs(status_filter, visa_only=True)

    if not jobs:
        st.info("No jobs here yet. Run a scan to find new postings.")
    else:
        st.caption(f"{len(jobs)} jobs")

        for job in jobs:
            score = job.get("relevance_score", 0) or 0
            score_color = "🟢" if score >= 80 else "🟡" if score >= 65 else "🔴"
            visa_warn = job.get("visa_warn", False)
            visa_positive = job.get("visa_positive", False)

            with st.container(border=True):
                c1, c2 = st.columns([5, 2])

                with c1:
                    title_line = f"**{job['title']}** — {job['company']}"
                    if job.get("is_fortune_200"):
                        title_line += " 🏆 F200"
                    if visa_positive:
                        title_line += " ✅ sponsors visas"
                    elif visa_warn:
                        title_line += " ⚠️ verify sponsorship"
                    st.markdown(title_line)

                    meta_parts = []
                    if job.get("salary"):
                        meta_parts.append(f"💰 {job['salary']}")
                    if job.get("location"):
                        meta_parts.append(f"📍 {job['location']}")
                    meta_parts.append(f"{score_color} {score}% match")
                    meta_parts.append(f"via {job.get('ats', '').upper()}")
                    st.caption("  ·  ".join(meta_parts))

                    matched = job.get("matched_keywords", [])
                    missing = job.get("missing_keywords", [])
                    if matched or missing:
                        kw_html = ""
                        for kw in matched[:6]:
                            kw_html += (
                                f'<span style="background:#EAF3DE;color:#27500A;'
                                f'padding:2px 8px;border-radius:99px;font-size:11px;'
                                f'margin-right:4px">{kw}</span>'
                            )
                        for kw in missing[:4]:
                            kw_html += (
                                f'<span style="background:#FCEBEB;color:#791F1F;'
                                f'padding:2px 8px;border-radius:99px;font-size:11px;'
                                f'margin-right:4px">{kw}</span>'
                            )
                        st.markdown(kw_html, unsafe_allow_html=True)

                    # View description expander
                    description = job.get("description", "")
                    if description:
                        with st.expander("View description"):
                            st.markdown(description[:4000] + ("…" if len(description) > 4000 else ""))

                    # Notes field
                    current_notes = job.get("notes") or ""
                    notes_key = f"notes_{job['job_id']}"
                    new_notes = st.text_area(
                        "Notes",
                        value=current_notes,
                        key=notes_key,
                        height=68,
                        placeholder="e.g. applied via LinkedIn, referral from John…",
                        label_visibility="collapsed"
                    )
                    if new_notes != current_notes:
                        update_job_notes(job["job_id"], new_notes)

                with c2:
                    btn_col1, btn_col2 = st.columns(2)
                    with btn_col1:
                        if st.button("Apply →", key=f"apply_{job['job_id']}", use_container_width=True):
                            resume = job.get("resume_path", "")
                            if not resume or not os.path.exists(resume):
                                with st.spinner("Tailoring resume…"):
                                    try:
                                        from tailor import tailor_resume
                                        rp, matched, missing = tailor_resume(resume_path, job)
                                        job["resume_path"] = rp
                                    except Exception as e:
                                        st.warning(f"Resume tailor failed: {e}")
                                        job["resume_path"] = resume_path
                            open_job_and_resume(job)
                            update_job_status(job["job_id"], "applied")
                            st.rerun()
                    with btn_col2:
                        if st.button("Skip", key=f"skip_{job['job_id']}", use_container_width=True):
                            update_job_status(job["job_id"], "skipped")
                            st.rerun()

                    if job.get("status") == "applied":
                        st.success("Applied ✓")


# ─── SETUP TAB ─────────────────────────────────────────────────────────────────

with tab_setup:
    st.markdown("### One-time setup: classify your 1,377 companies")
    st.markdown(
        "This runs once and takes ~60 minutes. It figures out which ATS platform "
        "each company uses so the daily scan knows where to look."
    )

    companies_classified = stats["companies_classified"]
    companies_total = stats["companies_total"]

    if companies_total == 0:
        st.info("Upload your employer list to get started.")
        emp_file = st.file_uploader("Upload h1b_unique_employers.txt / .csv", type=["txt", "csv"])
        if emp_file:
            lines = emp_file.read().decode("utf-8").splitlines()
            companies = []
            for line in lines:
                # Strip header rows and blank lines
                stripped = line.strip()
                if not stripped or stripped.lower() == "employer":
                    continue
                # Handle stray tab prefix (e.g. "1\tCOMPANY NAME")
                name = stripped.split("\t")[-1].strip()
                if name:
                    companies.append(name)
            from database import save_companies
            save_companies([{"name": c} for c in companies])
            st.success(f"Loaded {len(companies)} companies. Now run detection below.")
            st.rerun()
    else:
        st.metric("Companies classified", f"{companies_classified} / {companies_total}")

        if companies_classified < companies_total:
            if st.button("▶ Run ATS detection", type="primary"):
                from ats_detector import classify_companies
                from database import get_companies as gc

                unclassified = [
                    c["name"] for c in gc()
                    if not c.get("ats")
                ]
                st.info(f"Classifying {len(unclassified)} remaining companies...")
                prog = st.progress(0)

                def det_progress(done, total, name):
                    prog.progress(int(done / max(total, 1) * 100), text=f"Checking: {name}")

                classify_companies(unclassified, progress_callback=det_progress)
                st.success("Detection complete!")
                st.rerun()
        else:
            st.success("All companies classified!")

        from database import get_companies as gc_all
        all_cos = gc_all()
        from collections import Counter
        ats_counts = Counter(c.get("ats") or "unknown" for c in all_cos)

        st.markdown("**ATS breakdown:**")
        cols = st.columns(max(len(ats_counts), 1))
        for i, (ats, count) in enumerate(sorted(ats_counts.items(), key=lambda x: -x[1])):
            cols[i].metric(ats.title() if ats else "Unknown", count)


# ─── ACTIVITY LOG TAB ──────────────────────────────────────────────────────────

with tab_log:
    from database import get_conn
    import pandas as pd
    conn = get_conn()

    logs = conn.execute(
        "SELECT * FROM scan_log ORDER BY scanned_at DESC LIMIT 30"
    ).fetchall()
    conn.close()

    if logs:
        df = pd.DataFrame([dict(r) for r in logs])
        df["scanned_at"] = pd.to_datetime(df["scanned_at"]).dt.strftime("%b %d %H:%M")
        df = df.rename(columns={
            "scanned_at":    "Time",
            "total_fetched": "Fetched",
            "visa_rejected": "Visa rejected",
            "low_score":     "Low score",
            "new_jobs":      "Added to dashboard"
        })
        st.dataframe(
            df[["Time", "Fetched", "Visa rejected", "Low score", "Added to dashboard"]],
            use_container_width=True
        )
    else:
        st.info("No scan history yet.")
