# Job Tracker

Automated H1B-friendly job finder. Scans 1,377 company portals daily, filters visa rejections, scores relevance, and tailors your resume per job.

## Setup (one time, ~5 minutes)

### 1. Install dependencies
```bash
cd job-tracker
pip install -r requirements.txt
playwright install chromium
```

### 2. Add your API key
Copy the example env file and add your key:
```bash
cp .env.example .env
```
Then open `.env` and replace the placeholder with your key from
https://console.anthropic.com/settings/keys

### 3. Run the app
```bash
streamlit run app.py
```
Your browser will open automatically at http://localhost:8501

---

## First-time setup inside the app

1. **Settings (sidebar)**
   - Paste your Anthropic API key
   - Upload your resume (.pdf)
   - Set minimum salary and preferred locations

2. **Setup tab**
   - Upload `h1b_unique_employers.csv` (included in the repo)
   - Click "Run ATS detection" — takes ~60 min, walk away
   - Come back when it's done

3. **Dashboard tab**
   - Click "Scan for new jobs" every morning
   - Review the list, click "Apply →" for ones you want
   - The job opens in your browser + resume opens on your desktop

---

## Daily routine

1. Open terminal → `streamlit run app.py`
2. Click **Scan for new jobs**
3. Wait 5-10 minutes
4. Review jobs, click Apply for relevant ones
5. Fill the form, upload the tailored resume, submit

---

## File structure

```
job-tracker/
├── app.py              # Streamlit UI (main entry point)
├── scraper.py          # Fetches jobs from Greenhouse, Lever, Workday
├── ats_detector.py     # Classifies companies into ATS platforms
├── tailor.py           # Claude API resume tailoring + scoring
├── visa_filter.py      # Fast string-match visa rejection filter
├── database.py         # SQLite operations
├── requirements.txt
├── .env                # Your API key goes here
├── base_resume.pdf    # Auto-saved when you upload via the app
├── job_tracker.db      # Auto-created on first run
└── resumes/            # Tailored resumes saved here
```

---

## Keyword colors in the dashboard

- 🟢 **Green keywords** — in the job description AND in your tailored resume
- 🔴 **Red keywords** — in the job description but missing from your resume (consider adding manually before submitting)

---

## Notes

- Workday scraping requires Playwright (installed above). It's slower than Greenhouse/Lever.
- The daily scan costs roughly $0.50–$2.00 in Claude API credits depending on how many jobs pass the visa filter.
- All data stays local on your machine — nothing is sent anywhere except to the Anthropic API for scoring/tailoring.
