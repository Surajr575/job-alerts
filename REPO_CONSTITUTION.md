# Job Alerts Repo Constitution

This file is the source of truth for the job-alert repository. Any future work on this repo should read this file first and preserve the rules below unless the user explicitly changes them.

Last updated: 2026-11-27

## 1. Purpose

This repo runs a daily job-alert digest for Suraj R and emails a clean HTML report every day at 9:00 AM IST, even when there are no changes. It must work while the local Windows PC is off by using GitHub Actions.

The repo is not an application platform and should remain lightweight: one Python script, one saved report, one state file, one applied-job tracker, one workflow file, and supporting safety/config files.

## 2. Repository Facts

- Local folder: `C:\Users\Admin\Documents\Job Finder`
- Remote: `https://github.com/Surajr575/job-alerts.git`
- Visibility: private
- Branch: `main`
- Initial committed state: `babaa1b Add daily job alert automation`
- Current committed state: `917d762 Add applied job tracking`
- GitHub Actions schedule: `30 3 * * *` UTC = 9:00 AM IST
- Manual trigger: enabled via `workflow_dispatch`
- Runtime: `ubuntu-latest`
- Python version: `3.10`
- Cost expectation: free under GitHub Free private repo included Actions allowance for this lightweight daily job
- Gmail SMTP: `smtp.gmail.com`, port `587`
- GitHub CLI is not installed locally; repo operations are done with `git` and the GitHub web UI

## 3. Source Of Truth Files

- `job_alerts.py`: main checker and email digest generator
- `Job_Search_Results_2026-11-27.md`: saved verified job-search results; do not repeat the full search unless explicitly asked
- `job_alert_state.json`: persistent seen-job state; must be committed back after each GitHub Actions run
- `applied_jobs.json`: persistent applied-job tracker; must be committed back after each GitHub Actions run and after any local mark/unmark command
- `.github/workflows/daily_job_alerts.yml`: GitHub Actions workflow
- `.env.example`: placeholder-only template
- `.gitignore`: excludes `.env`, `__pycache__/`, and `*.pyc`

Never commit:
- `.env`
- resume PDFs
- Gmail App Password
- personal secrets or tokens

The resume PDFs in the local folder are intentionally untracked:
- `Suraj_R_Software_Engineer_Formatted.pdf`
- `Suraj_R_AI_ML_GenAI_Engineer_Formatted.pdf`
- `Suraj_R_AI_Agent_LLM_Engineer_Formatted.pdf`

## 4. Secrets

GitHub repository secrets:

- `GMAIL_USER`: Gmail address used to send alerts
- `GMAIL_APP_PASSWORD`: Gmail app password, not the normal Gmail password
- `ALERT_TO`: recipient email address

Local `.env` uses the same variables plus:

- `SMTP_HOST=smtp.gmail.com`
- `SMTP_PORT=587`

Rules:

- Never print secret values.
- Never paste secret values into chat, issues, commits, logs, or docs.
- Never add `.env` to Git.
- GitHub workflow should read secrets from environment variables, not from a committed `.env`.

## 5. Workflow Contract

File: `.github/workflows/daily_job_alerts.yml`

The workflow must preserve these behaviors:

1. Run daily at 9:00 AM IST using cron `30 3 * * *`.
2. Support manual `Run workflow`.
3. Check out the repo.
4. Set up Python 3.10.
5. Run `python job_alerts.py --send-empty`.
6. Pass Gmail/GitHub secrets as environment variables.
7. Commit `job_alert_state.json` and `applied_jobs.json` back to `main` after a successful run.

The state commit step is essential. GitHub runners are ephemeral. Without committing `job_alert_state.json`, every run would look like a first run and duplicate jobs would be emailed repeatedly. Without committing `applied_jobs.json`, GitHub would not know which jobs the user marked as applied.

## 6. Email Format Contract

The email is multipart:

- HTML version for readable Gmail display
- Plain-text fallback for compatibility

Subject format:

`[Job Alert] DD Mon YYYY — N new, N changed, N removed`

HTML structure:

- Dark header with title `Daily Job Alert` and IST timestamp
- Four summary cards: New, Changed, Removed, Applied / Skipped
- Checked/active/applied-skipped count strip
- Sections:
  - `New openings`
  - `Changed openings`
  - `Removed or inactive`
- Each job card includes:
  - Company — title
  - NEW or CHANGED badge
  - Source
  - Reason, when changed
  - Location, experience, salary, posted, match, recommended resume
  - Skill gaps
  - Apply now button linking to the official URL
- Clean Arial-based inline CSS, no external assets
- No emojis
- No clumsy plain-text dumping as the primary email view

The current format was manually tested and confirmed by the user.

## 7. Alert Logic

The script checks both saved URLs and fresh public ATS sources unless restricted by flags.

Saved source:
- URLs parsed from `Job_Search_Results_2026-11-27.md`

Fresh sources:
- Ashby API: AiPrise, Parspec
- Greenhouse API: SuperApp, Cognite

Recheck-only sources:
- Wellfound
- Cutshort
- Instahyre

Excluded/unreliable sources from the original search:
- Naukri: blank/tracking-pixel pages
- Foundit: `403`
- Indeed: `401`
- LinkedIn: duplicate `404`
- Tiriel: `410`

Current caveats:
- The saved Cognite direct URL can redirect to `error=true`; the script marks it as a redirect error.
- Fresh Cognite Greenhouse roles with 3–6 years were filtered out by the experience rule.
- Senior/mid-level titles are filtered where experience/title data is available.

Detection logic:

- State is keyed by canonical URL.
- Applied tracking is keyed by canonical URL plus normalized company/title fingerprint.
- New job: active job URL not in state and not marked applied.
- Changed job: active job with status change or salary change and not marked applied.
- Removed/inactive: previously active state entry that is now found but not active and not marked applied.
- Applied job: suppressed from New, Changed, and Removed sections.
- Same role reposted with a different URL is still suppressed if company/title fingerprint matches an applied record.
- Same company with a different role is still shown because the fingerprint differs.
- `--send-empty` sends a daily summary even when all counts are zero.
- The summary shows how many active jobs were already applied and skipped.

Applied tracker commands:

```powershell
python job_alerts.py --mark-applied "JOB_URL"
python job_alerts.py --unmark-applied "JOB_URL"
python job_alerts.py --list-applied
```

Operational commands:

```powershell
python job_alerts.py --dry-run
python job_alerts.py --fresh-only --send-empty
python job_alerts.py --saved-only --send-empty
python job_alerts.py --baseline
```

After marking or unmarking an applied job locally, push `applied_jobs.json` so the GitHub workflow sees the change. Future emails will then suppress that job.

## 8. Job Search Context

Candidate:

- Suraj R
- Bengaluru, India
- 30 days notice
- Current: Software Engineer/SDE at Quoqo Technologies Pvt Ltd
- Prior: Software Developer Intern at Quoqo; Data Analyst Intern at Bosch Limited
- Education: B.E. Artificial Intelligence & Machine Learning, CGPA 8.99
- Stack: Python, Django, React, SQL, Docker, MongoDB, Machine Learning, LLMs, AI Agents, MCP

Preferences:

- Bengaluru or Remote India
- 0–2 years roles
- Expected CTC above ₹6 LPA, preferably ₹8–15 LPA+
- Product companies, startups, MNCs, good engineering organizations
- Roles: SDE, Software Engineer, Backend, Full Stack, Python, AI Engineer, AI/ML, GenAI, LLM, AI Agent, Applied AI

Integrity rules:

- No invented qualifications, salaries, dates, or URLs.
- Only claim sources actually accessed.
- No employer-facing contact or applications are handled by this repo.
- Do not fabricate active openings.
- Do not claim a vacancy is verified if the source was blocked or unavailable.

## 9. Change Procedure

Before changing anything:

1. Read this file.
2. Read `job_alerts.py` around `build_digest`, `send_email`, `main`, and the workflow file if changing alerts.
3. Preserve secret handling and state persistence.
4. Keep the email format clean and card-based.
5. Do not add dependencies unless truly necessary and explicitly approved.
6. Run:

```powershell
python -m py_compile job_alerts.py
python job_alerts.py --dry-run
```

7. If email code changes, send a controlled test email only after confirming no secret values are printed.
8. If workflow changes, validate YAML structure manually and keep the cron time and state commit step intact.
9. Do not commit unless explicitly asked by the user.

## 10. Current Status

- Repo created and pushed to GitHub.
- GitHub Secrets added by the user.
- Workflow manually triggered and formatted email confirmed received by the user.
- Applied-job tracker implemented and tested; a marked role was skipped and counted in the summary.
- Daily schedule is active at 9:00 AM IST.
- Local Git working tree shows only resume PDFs as untracked; this is expected.
- `.env` exists locally, is ignored, and must remain untracked.
- No secrets were uploaded to GitHub repo files.

## 11. Future Intent

Given no contrary instruction, future work should be limited to:

- refreshing job results into a new dated report,
- adding/removing verified job sources,
- improving filters,
- improving email readability,
- fixing workflow failures,
- preserving the clean daily digest, no-duplicate behavior, and applied-job suppression.

Do not turn this repo into a job application tool unless the user explicitly asks.
