from __future__ import annotations

import argparse
import html
import json
import os
import re
import smtplib
import ssl
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
STATE_PATH = BASE_DIR / "job_alert_state.json"
APPLIED_PATH = BASE_DIR / "applied_jobs.json"

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122 Safari/537.36"
TITLE_INCLUDE = re.compile(r"(software\s*engineer|backend|back\s*end|full\s*stack|python|data\s*developer|ai/ml|machine\s*learning|generative\s*ai|llm|agentic|applied\s*ai)", re.I)
TITLE_EXCLUDE = re.compile(r"\b(head|director|staff|principal|senior|sr|manager|lead|iii|iv|mid[\s-]?level)\b", re.I)
LOCATION_INCLUDE = re.compile(r"(bengaluru|bangalore|india|remote)", re.I)
EXPERIENCE_PATTERN = re.compile(r"\b\d+\s*\+?\s*(?:-|–|to)?\s*\d*\s*years?\b", re.I)
EXPERIENCE_YEAR_PATTERN = re.compile(r"\b\d+\b")


class HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style"}:
            self.skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style"} and self.skip_depth > 0:
            self.skip_depth -= 1
        if tag in {"p", "div", "li", "br", "h1", "h2", "h3"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self.skip_depth == 0:
            self.parts.append(data)

    def text(self) -> str:
        return re.sub(r"\s+", " ", "".join(self.parts)).strip()


@dataclass
class Job:
    company: str
    title: str
    location: str
    experience: str
    salary: str
    posted: str
    match: str
    resume: str
    gaps: str
    url: str
    source: str
    status: str = "active"


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def canonical_url(url: str) -> str:
    url = url.strip()
    url = re.sub(r"^http://", "https://", url)
    url = re.sub(r"https://job-boards\.eu\.greenhouse\.io/", "https://job-boards.greenhouse.io/", url)
    if "jobs.ashbyhq.com" in url:
        url = re.sub(r"/application/?$", "", url)
    return url.rstrip("/")


def job_fingerprint(company: str, title: str) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", f"{company} {title}".lower()).strip()
    return re.sub(r"\s+", "-", text)


def plain_text(html: str) -> str:
    parser = HTMLTextExtractor()
    parser.feed(html)
    return parser.text()


def fetch_url(url: str, timeout: int) -> tuple[int, str, str]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(1024 * 1024)
            charset = response.headers.get_content_charset() or "utf-8"
            return response.status, response.geturl(), raw.decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:
            body = ""
        return exc.code, str(exc.url), body
    except Exception as exc:
        return 0, url, str(exc)


def fetch_json(url: str, timeout: int) -> dict:
    status, final_url, body = fetch_url(url, timeout)
    if not 200 <= status < 300:
        raise RuntimeError(f"HTTP {status} from {final_url}")
    return json.loads(body)


def recommend_resume(title: str) -> str:
    lowered = title.lower()
    if any(word in lowered for word in ("agent", "llm", "mcp", "agentic")):
        return "Suraj_R_AI_Agent_LLM_Engineer_Formatted.pdf"
    if any(word in lowered for word in ("ai/ml", "ai ", "machine learning", "generative", "ml engineer", "applied ai")):
        return "Suraj_R_AI_ML_GenAI_Engineer_Formatted.pdf"
    return "Suraj_R_Software_Engineer_Formatted.pdf"


def experience_from_text(text: str) -> str:
    match = EXPERIENCE_PATTERN.search(text)
    return match.group(0) if match else "Not stated"


def experience_ok(text: str) -> bool:
    matches = EXPERIENCE_PATTERN.findall(text)
    if not matches:
        return True
    values = [int(value) for phrase in matches for value in EXPERIENCE_YEAR_PATTERN.findall(phrase)]
    if any(value > 3 for value in values):
        return False
    if "+" in text and any(value >= 3 for value in values):
        return False
    return True


def posted_from_iso(value: str) -> str:
    return value[:10] if value else "Not shown"


def is_target_job(title: str, location: str) -> bool:
    return bool(TITLE_INCLUDE.search(title) and LOCATION_INCLUDE.search(location) and not TITLE_EXCLUDE.search(title))


def parse_saved_report(path: Path) -> list[Job]:
    jobs: list[Job] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 10:
            continue
        url = cells[9]
        if not url.startswith("http"):
            continue
        jobs.append(
            Job(
                company=cells[0],
                title=cells[1],
                location=cells[2],
                experience=cells[3],
                salary=cells[4],
                posted=cells[5],
                match=cells[6],
                resume=cells[7],
                gaps=cells[8],
                url=url,
                source="saved_report",
                status="unknown",
            )
        )
    return jobs


def recheck_saved(jobs: Iterable[Job], timeout: int) -> list[Job]:
    checked: list[Job] = []
    expired_phrases = (
        "this job is no longer available",
        "this job has expired",
        "position has been filled",
        "job not found",
    )
    for job in jobs:
        status_code, final_url, body = fetch_url(job.url, timeout)
        text = plain_text(body).lower()
        redirect_error = "error=true" in final_url.lower()
        if 200 <= status_code < 300 and not redirect_error and not any(phrase in text for phrase in expired_phrases):
            status = "active"
        elif redirect_error:
            status = "redirect error"
        elif status_code == 0:
            status = "fetch error"
        else:
            status = f"HTTP {status_code}"
        if canonical_url(final_url) != canonical_url(job.url) and status == "active":
            job.gaps = f"{job.gaps}; redirected to {final_url}".strip("; ")
        job.status = status
        checked.append(job)
    return checked


def fresh_ashby(timeout: int) -> list[Job]:
    jobs: list[Job] = []
    boards = [("aiprise", "AiPrise"), ("parspec", "Parspec")]
    for board, company in boards:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
        try:
            data = fetch_json(url, timeout)
        except Exception as exc:
            print(f"Ashby check failed for {board}: {exc}", file=sys.stderr)
            continue
        for item in data.get("jobs", []):
            title = str(item.get("title", ""))
            location = str(item.get("location", ""))
            description = plain_text(str(item.get("descriptionHtml", "")))
            if not is_target_job(title, location) or not item.get("isListed", True) or not experience_ok(description):
                continue
            compensation = item.get("compensation") or {}
            if isinstance(compensation, dict):
                salary = str(compensation.get("scrapeableCompensationSalarySummary") or compensation.get("compensationTierSummary") or "Not disclosed")
            else:
                salary = "Not disclosed"
            jobs.append(
                Job(
                    company=company,
                    title=title,
                    location=location,
                    experience=experience_from_text(description),
                    salary=salary,
                    posted=posted_from_iso(str(item.get("publishedAt", ""))),
                    match="",
                    resume=recommend_resume(title),
                    gaps="Review official description",
                    url=str(item.get("applyUrl") or item.get("jobUrl") or ""),
                    source=f"ashby_api:{board}",
                    status="active",
                )
            )
    return jobs


def fresh_greenhouse(timeout: int) -> list[Job]:
    jobs: list[Job] = []
    boards = [("superapp", "SuperApp"), ("cognite", "Cognite")]
    for board, company in boards:
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
        try:
            data = fetch_json(url, timeout)
        except Exception as exc:
            print(f"Greenhouse check failed for {board}: {exc}", file=sys.stderr)
            continue
        for item in data.get("jobs", []):
            title = str(item.get("title", ""))
            location_obj = item.get("location") or {}
            location = str(location_obj.get("name", "")) if isinstance(location_obj, dict) else str(location_obj)
            if not is_target_job(title, location):
                continue
            description = plain_text(html.unescape(str(item.get("content", ""))))
            if not EXPERIENCE_PATTERN.search(description):
                detail_url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{item.get('id')}"
                try:
                    detail = fetch_json(detail_url, timeout)
                    description = plain_text(html.unescape(str(detail.get("content", ""))))
                except Exception as exc:
                    print(f"Greenhouse detail check failed for {item.get('id')}: {exc}", file=sys.stderr)
            if not experience_ok(description):
                continue
            jobs.append(
                Job(
                    company=company,
                    title=title,
                    location=location,
                    experience=experience_from_text(description),
                    salary="Not disclosed",
                    posted=posted_from_iso(str(item.get("updated_at", ""))),
                    match="",
                    resume=recommend_resume(title),
                    gaps="Review official description",
                    url=str(item.get("absolute_url", "")),
                    source=f"greenhouse_api:{board}",
                    status="active",
                )
            )
    return jobs


def dedupe_jobs(jobs: Iterable[Job]) -> list[Job]:
    merged: dict[str, Job] = {}
    for job in jobs:
        if not job.url:
            continue
        key = canonical_url(job.url)
        existing = merged.get(key)
        if existing is None:
            merged[key] = job
            continue
        preferred = job if job.source != "saved_report" and existing.source == "saved_report" else existing
        other = existing if preferred is job else job
        if preferred.salary in {"", "Not disclosed"} and other.salary not in {"", "Not disclosed"}:
            preferred.salary = other.salary
        if not preferred.match and other.match:
            preferred.match = other.match
        if not preferred.gaps and other.gaps:
            preferred.gaps = other.gaps
        if other.status == "active":
            preferred.status = "active"
        if other.source not in preferred.source:
            preferred.source = f"{preferred.source}+{other.source}"
        merged[key] = preferred
    return list(merged.values())


def load_state(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(path: Path, state: dict[str, dict]) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    temp.replace(path)


def load_applied(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_applied(path: Path, applied: dict[str, dict]) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(applied, indent=2, sort_keys=True), encoding="utf-8")
    temp.replace(path)


def applied_indexes(applied: dict[str, dict]) -> tuple[set[str], set[str]]:
    urls = {canonical_url(str(record.get("url", ""))) for record in applied.values() if record.get("url")}
    fingerprints = {
        str(record.get("fingerprint"))
        for record in applied.values()
        if record.get("fingerprint")
    }
    return urls, fingerprints


def is_applied(job: Job, applied_urls: set[str], applied_fingerprints: set[str]) -> bool:
    key = canonical_url(job.url)
    fingerprint = job_fingerprint(job.company, job.title)
    return bool(key in applied_urls or fingerprint in applied_fingerprints)


def job_record(job: Job, now: str, first_seen: str) -> dict:
    record = asdict(job)
    record["key"] = canonical_url(job.url)
    record["first_seen"] = first_seen
    record["last_seen"] = now
    return record


def clean_display(value: object) -> str:
    text = str(value).strip() if value else ""
    return text.replace("`", "") or "n/a"


def esc(value: object) -> str:
    return html.escape(clean_display(value), quote=True)


def format_job(job: Job, reason: str = "") -> str:
    lines = [f"- {clean_display(job.company)} — {clean_display(job.title)}"]
    if reason:
        lines.append(f"  Reason: {clean_display(reason)}")
    lines.append(f"  Location: {clean_display(job.location)} | Experience: {clean_display(job.experience)} | Salary: {clean_display(job.salary)} | Posted: {clean_display(job.posted)} | Match: {clean_display(job.match)}")
    lines.append(f"  URL: {clean_display(job.url)}")
    lines.append(f"  Recommended resume: {clean_display(job.resume)}")
    lines.append(f"  Skill gaps: {clean_display(job.gaps) if job.gaps else 'Review official description'}")
    return "\n".join(lines)


def empty_block(text: str) -> str:
    return (
        "<div style='padding:12px 14px;background:#f9fafb;border:1px solid #e5e7eb;"
        f"border-radius:8px;color:#6b7280;font-size:13px;line-height:1.5;'>{esc(text)}</div>"
    )


def format_job_html(job: Job, reason: str = "") -> str:
    badge = "CHANGED" if reason else "NEW"
    badge_color = "#b45309" if reason else "#0f766e"
    reason_html = (
        "<div style='margin-top:10px;padding:8px 10px;background:#fffbeb;border:1px solid #fde68a;"
        f"border-radius:6px;color:#92400e;font-size:12px;line-height:1.5;'><strong>Reason:</strong> {esc(reason)}</div>"
        if reason
        else ""
    )
    apply_html = (
        f"<a href='{html.escape(job.url, quote=True)}' style='display:inline-block;margin-top:14px;padding:9px 16px;"
        "background:#111827;color:#ffffff;text-decoration:none;border-radius:6px;font-size:13px;font-weight:700;'>Apply now</a>"
        if job.url
        else "<div style='margin-top:14px;color:#6b7280;font-size:13px;'>Official link unavailable.</div>"
    )
    return f"""<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin-top:10px;border:1px solid #e5e7eb;border-radius:10px;background:#ffffff;'>
      <tr><td style='padding:14px 16px;'>
        <div style='font-size:16px;font-weight:700;line-height:1.35;color:#111827;'>{esc(job.company)} — {esc(job.title)}</div>
        <div style='margin-top:6px;font-size:12px;color:#6b7280;'>
          <span style='display:inline-block;padding:3px 8px;background:{badge_color};color:#ffffff;border-radius:999px;font-size:11px;font-weight:700;'>{badge}</span>
          <span style='margin-left:8px;'>Source: {esc(job.source)}</span>
        </div>
        {reason_html}
        <table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin-top:12px;font-size:13px;color:#374151;line-height:1.6;'>
          <tr>
            <td width='50%' style='padding:3px 0;'><strong>Location:</strong> {esc(job.location)}</td>
            <td width='50%' style='padding:3px 0;'><strong>Experience:</strong> {esc(job.experience)}</td>
          </tr>
          <tr>
            <td width='50%' style='padding:3px 0;'><strong>Salary:</strong> {esc(job.salary)}</td>
            <td width='50%' style='padding:3px 0;'><strong>Posted:</strong> {esc(job.posted)}</td>
          </tr>
          <tr>
            <td width='50%' style='padding:3px 0;'><strong>Match:</strong> {esc(job.match)}</td>
            <td width='50%' style='padding:3px 0;'><strong>Resume:</strong> {esc(job.resume)}</td>
          </tr>
        </table>
        <div style='margin-top:10px;padding:10px 12px;background:#f8fafc;border-radius:6px;color:#475569;font-size:13px;line-height:1.5;'><strong>Skill gaps:</strong> {esc(job.gaps) if job.gaps else 'Review official description'}</div>
        {apply_html}
      </td></tr>
    </table>"""


def format_removed_html(record: dict) -> str:
    url = str(record.get("url", ""))
    link_html = (
        f"<a href='{html.escape(url, quote=True)}' style='color:#2563eb;font-size:12px;text-decoration:none;'>View listing</a>"
        if url
        else ""
    )
    return f"""<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin-top:10px;border:1px solid #e5e7eb;border-radius:10px;background:#ffffff;'>
      <tr><td style='padding:14px 16px;'>
        <div style='font-size:15px;font-weight:700;color:#111827;'>{esc(record.get('company', ''))} — {esc(record.get('title', ''))}</div>
        <div style='margin-top:6px;font-size:12px;color:#6b7280;'>Last known status: {esc(record.get('status', ''))}</div>
        {link_html}
      </td></tr>
    </table>"""


def format_active_html(job: Job) -> str:
    apply_html = (
        f"<a href='{html.escape(job.url, quote=True)}' style='display:inline-block;margin-top:8px;color:#2563eb;font-size:12px;font-weight:700;text-decoration:none;'>Apply now</a>"
        if job.url
        else "<div style='margin-top:8px;color:#6b7280;font-size:12px;'>Official link unavailable.</div>"
    )
    return f"""<div style='margin-top:10px;padding:12px 14px;border:1px solid #e5e7eb;border-radius:8px;background:#ffffff;'>
      <div style='font-size:14px;font-weight:700;line-height:1.4;color:#111827;'>{esc(job.company)} — {esc(job.title)}</div>
      <div style='margin-top:5px;font-size:12px;color:#6b7280;line-height:1.5;'>{esc(job.location)} | {esc(job.experience)} | {esc(job.salary)} | Match: {esc(job.match)} | Source: {esc(job.source)}</div>
      {apply_html}
    </div>"""


def section_html(title: str, items_html: str, count: int) -> str:
    return f"""<div style='margin-top:20px;'>
      <div style='font-size:15px;font-weight:700;color:#111827;margin-bottom:8px;'>{esc(title)} <span style='display:inline-block;margin-left:6px;padding:2px 8px;background:#e5e7eb;color:#374151;border-radius:999px;font-size:11px;'>{count}</span></div>
      {items_html}
    </div>"""


def build_digest(new_jobs: list[Job], changed_jobs: list[tuple[Job, str]], removed_jobs: list[dict], checked_count: int, active_count: int, applied_suppressed: int, active_jobs: list[Job]) -> tuple[str, str, str]:
    now_dt = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    now = now_dt.strftime("%d %b %Y, %I:%M %p IST")
    short_date = now_dt.strftime("%d %b %Y")
    subject = f"[Job Alert] {short_date} — {len(new_jobs)} new, {len(changed_jobs)} changed, {len(removed_jobs)} removed"

    plain_lines = [
        f"Daily Job Alert — {now}",
        f"Checked {checked_count} listings; {active_count} currently active; {applied_suppressed} already applied and skipped.",
        "",
        f"ACTIVE OPENINGS ({len(active_jobs)})",
    ]
    if active_jobs:
        for job in active_jobs:
            plain_lines.append(f"- {clean_display(job.company)} — {clean_display(job.title)} | {clean_display(job.location)} | {clean_display(job.experience)} | {clean_display(job.salary)} | Match: {clean_display(job.match)} | {clean_display(job.url)}")
    else:
        plain_lines.append("None.")
    plain_lines.extend(["", f"NEW ({len(new_jobs)})"])
    plain_lines.extend(format_job(job) for job in new_jobs) if new_jobs else plain_lines.append("None.")
    plain_lines.extend(["", f"CHANGED ({len(changed_jobs)})"])
    plain_lines.extend(format_job(job, reason) for job, reason in changed_jobs) if changed_jobs else plain_lines.append("None.")
    plain_lines.extend(["", f"REMOVED OR INACTIVE ({len(removed_jobs)})"])
    if removed_jobs:
        for record in removed_jobs:
            plain_lines.append(f"- {clean_display(record.get('company', ''))} — {clean_display(record.get('title', ''))}")
            plain_lines.append(f"  URL: {clean_display(record.get('url', ''))}")
            plain_lines.append(f"  Last known status: {clean_display(record.get('status', ''))}")
    else:
        plain_lines.append("None.")

    active_html = "".join(format_active_html(job) for job in active_jobs) if active_jobs else empty_block("No active openings found today.")
    new_html = "".join(format_job_html(job) for job in new_jobs) if new_jobs else empty_block("No new openings today.")
    changed_html = "".join(format_job_html(job, reason) for job, reason in changed_jobs) if changed_jobs else empty_block("No changed openings today.")
    removed_html = "".join(format_removed_html(record) for record in removed_jobs) if removed_jobs else empty_block("No removed or inactive openings today.")

    html_body = f"""<!doctype html>
<html>
<body style='margin:0;padding:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;'>
<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='background:#f3f4f6;padding:24px 12px;'>
  <tr><td align='center'>
    <table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='max-width:720px;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;'>
      <tr><td style='background:#111827;padding:20px 24px;border-radius:12px 12px 0 0;'>
        <div style='font-size:20px;font-weight:700;color:#ffffff;'>Daily Job Alert</div>
        <div style='margin-top:5px;font-size:13px;color:#d1d5db;'>{esc(now)}</div>
      </td></tr>
      <tr><td style='padding:18px 24px 6px 24px;'>
        <table role='presentation' width='100%' cellpadding='0' cellspacing='0'>
          <tr>
            <td width='25%' style='padding:0 5px 0 0;'><div style='padding:12px;background:#ecfdf5;border:1px solid #a7f3d0;border-radius:8px;text-align:center;'><div style='font-size:22px;font-weight:700;color:#0f766e;'>{len(new_jobs)}</div><div style='margin-top:2px;font-size:12px;color:#047857;font-weight:700;'>NEW</div></div></td>
            <td width='25%' style='padding:0 5px;'><div style='padding:12px;background:#fffbeb;border:1px solid #fde68a;border-radius:8px;text-align:center;'><div style='font-size:22px;font-weight:700;color:#b45309;'>{len(changed_jobs)}</div><div style='margin-top:2px;font-size:12px;color:#92400e;font-weight:700;'>CHANGED</div></div></td>
            <td width='25%' style='padding:0 5px;'><div style='padding:12px;background:#fef2f2;border:1px solid #fecaca;border-radius:8px;text-align:center;'><div style='font-size:22px;font-weight:700;color:#b91c1c;'>{len(removed_jobs)}</div><div style='margin-top:2px;font-size:12px;color:#991b1b;font-weight:700;'>REMOVED</div></div></td>
            <td width='25%' style='padding:0 0 0 5px;'><div style='padding:12px;background:#f3f4f6;border:1px solid #d1d5db;border-radius:8px;text-align:center;'><div style='font-size:22px;font-weight:700;color:#4b5563;'>{applied_suppressed}</div><div style='margin-top:2px;font-size:11px;color:#374151;font-weight:700;'>APPLIED / SKIPPED</div></div></td>
          </tr>
        </table>
        <div style='margin-top:12px;padding:10px 12px;background:#f8fafc;border-radius:8px;color:#475569;font-size:13px;line-height:1.5;'>Checked {checked_count} listings; <strong>{active_count}</strong> currently active; <strong>{applied_suppressed}</strong> already applied and skipped.</div>
      </td></tr>
      <tr><td style='padding:0 24px 18px 24px;'>
        {section_html('Active openings', active_html, len(active_jobs))}
        {section_html('New openings', new_html, len(new_jobs))}
        {section_html('Changed openings', changed_html, len(changed_jobs))}
        {section_html('Removed or inactive', removed_html, len(removed_jobs))}
      </td></tr>
      <tr><td style='padding:14px 24px;border-top:1px solid #e5e7eb;color:#6b7280;font-size:11px;line-height:1.5;'>Generated automatically from verified sources. Do not reply to this email.</td></tr>
    </table>
  </td></tr>
</table>
</body>
</html>"""

    return "\n".join(plain_lines), html_body, subject


def send_email(subject: str, plain_body: str, html_body: str) -> None:
    gmail_user = env("GMAIL_USER")
    app_password = env("GMAIL_APP_PASSWORD")
    recipient = env("ALERT_TO", gmail_user)
    host = env("SMTP_HOST", "smtp.gmail.com")
    port = int(env("SMTP_PORT", "587"))
    if not gmail_user or not app_password or not recipient:
        raise RuntimeError("Missing GMAIL_USER, GMAIL_APP_PASSWORD, or ALERT_TO in local .env")
    message = EmailMessage()
    message["From"] = gmail_user
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(plain_body)
    message.add_alternative(html_body, subtype="html")
    context = ssl.create_default_context()
    with smtplib.SMTP(host, port, timeout=20) as server:
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(gmail_user, app_password)
        server.send_message(message)


def update_state(path: Path, state: dict[str, dict], jobs: Iterable[Job]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    for job in jobs:
        key = canonical_url(job.url)
        if not key:
            continue
        existing = state.get(key)
        first_seen = existing.get("first_seen", now) if existing else now
        state[key] = job_record(job, now, first_seen)
    save_state(path, state)


def find_job_metadata(url: str, report: Path, state: dict[str, dict]) -> dict[str, str]:
    key = canonical_url(url)
    record = state.get(key)
    if record:
        return {
            "url": str(record.get("url") or url),
            "company": str(record.get("company") or ""),
            "title": str(record.get("title") or ""),
        }
    for job in parse_saved_report(report):
        if canonical_url(job.url) == key:
            return {"url": job.url, "company": job.company, "title": job.title}
    return {"url": url, "company": "", "title": ""}


def mark_applied(url: str, report: Path) -> None:
    key = canonical_url(url)
    if not key:
        raise SystemExit("Provide a valid job URL to mark as applied.")
    applied = load_applied(APPLIED_PATH)
    metadata = find_job_metadata(url, report, load_state(STATE_PATH))
    fingerprint = job_fingerprint(metadata["company"], metadata["title"]) if metadata["company"] and metadata["title"] else ""
    applied[key] = {
        "url": metadata["url"],
        "company": metadata["company"],
        "title": metadata["title"],
        "fingerprint": fingerprint,
        "marked_at": datetime.now(timezone.utc).isoformat(),
    }
    save_applied(APPLIED_PATH, applied)
    label = f"{metadata['company']} — {metadata['title']}" if metadata["company"] and metadata["title"] else key
    print(f"Marked applied: {label}")


def unmark_applied(url: str) -> None:
    key = canonical_url(url)
    applied = load_applied(APPLIED_PATH)
    if key not in applied:
        print("No applied record found for that URL.")
        return
    record = applied.pop(key)
    save_applied(APPLIED_PATH, applied)
    label = f"{record.get('company', '')} — {record.get('title', '')}".strip(" —")
    print(f"Removed applied record: {label or key}")


def list_applied() -> None:
    applied = load_applied(APPLIED_PATH)
    if not applied:
        print("No applied jobs recorded.")
        return
    for record in sorted(applied.values(), key=lambda item: str(item.get("marked_at", ""))):
        label = f"{record.get('company', '')} — {record.get('title', '')}".strip(" —") or "Unknown role"
        print(f"{label} | {record.get('url', '')} | {record.get('marked_at', '')}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="On-demand job alert digest using saved results and public ATS APIs.")
    parser.add_argument("--report", default=str(BASE_DIR / "Job_Search_Results_2026-11-27.md"))
    parser.add_argument("--timeout", type=int, default=10)
    parser.add_argument("--dry-run", action="store_true", help="Print the digest without sending email or updating state.")
    parser.add_argument("--baseline", action="store_true", help="Mark current active jobs as seen without sending email.")
    parser.add_argument("--send-empty", action="store_true", help="Send an email even when there are no changes.")
    parser.add_argument("--saved-only", action="store_true", help="Only recheck URLs from the saved report.")
    parser.add_argument("--fresh-only", action="store_true", help="Only check public ATS APIs for fresh listings.")
    parser.add_argument("--mark-applied", metavar="URL", help="Mark a job URL as applied and exit.")
    parser.add_argument("--unmark-applied", metavar="URL", help="Remove a job URL from the applied tracker and exit.")
    parser.add_argument("--list-applied", action="store_true", help="List jobs marked as applied and exit.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_env(ENV_PATH)
    report = Path(args.report).expanduser().resolve()
    if not report.exists():
        raise SystemExit(f"Report not found: {report}")
    if args.saved_only and args.fresh_only:
        raise SystemExit("Use only one of --saved-only or --fresh-only.")
    if args.list_applied:
        list_applied()
        return 0
    if args.mark_applied:
        mark_applied(args.mark_applied, report)
        return 0
    if args.unmark_applied:
        unmark_applied(args.unmark_applied)
        return 0

    jobs: list[Job] = []
    if not args.fresh_only:
        print("Checking saved report URLs...", file=sys.stderr)
        jobs.extend(recheck_saved(parse_saved_report(report), args.timeout))
    if not args.saved_only:
        print("Checking public ATS APIs...", file=sys.stderr)
        jobs.extend(fresh_ashby(args.timeout))
        jobs.extend(fresh_greenhouse(args.timeout))

    jobs = dedupe_jobs(jobs)
    by_key = {canonical_url(job.url): job for job in jobs if job.url}
    state = load_state(STATE_PATH)
    applied = load_applied(APPLIED_PATH)
    applied_urls, applied_fingerprints = applied_indexes(applied)
    now = datetime.now(timezone.utc).isoformat()

    if args.baseline:
        if not args.dry_run:
            update_state(STATE_PATH, state, [job for job in jobs if job.status == "active"])
        print(f"Baseline recorded for {sum(1 for job in jobs if job.status == 'active')} active jobs.")
        return 0

    new_jobs: list[Job] = []
    changed_jobs: list[tuple[Job, str]] = []
    for job in jobs:
        if job.status != "active":
            continue
        if is_applied(job, applied_urls, applied_fingerprints):
            continue
        key = canonical_url(job.url)
        record = state.get(key)
        if not record:
            new_jobs.append(job)
            continue
        reasons: list[str] = []
        if record.get("status") != "active":
            reasons.append("status became active")
        old_salary = str(record.get("salary", ""))
        if old_salary and job.salary not in {"", "Not disclosed"} and old_salary != job.salary:
            reasons.append("salary changed")
        if reasons:
            changed_jobs.append((job, "; ".join(reasons)))

    removed_jobs: list[dict] = []
    for key, record in state.items():
        if record.get("status") != "active":
            continue
        current = by_key.get(key)
        if current is None:
            continue
        if current.status != "active":
            record_fingerprint = job_fingerprint(str(record.get("company", "")), str(record.get("title", "")))
            if key in applied_urls or record_fingerprint in applied_fingerprints:
                continue
            removed_jobs.append(record)

    active_jobs = [job for job in jobs if job.status == "active"]
    applied_suppressed = sum(1 for job in active_jobs if is_applied(job, applied_urls, applied_fingerprints))
    digest_text, digest_html, subject = build_digest(new_jobs, changed_jobs, removed_jobs, len(jobs), len(active_jobs), applied_suppressed, active_jobs)

    if args.dry_run:
        print(digest_text)
        return 0

    update_state(STATE_PATH, state, jobs)

    has_changes = bool(new_jobs or changed_jobs or removed_jobs)
    if not has_changes and not args.send_empty:
        print("No new or changed openings; no email sent.")
        return 0

    ist_today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date().isoformat()
    meta = state.setdefault("__meta__", {})
    if meta.get("last_digest_date") == ist_today:
        print(f"Digest already sent today ({ist_today}); skipping duplicate email.")
        return 0

    send_email(subject, digest_text, digest_html)
    meta["last_digest_date"] = ist_today
    save_state(STATE_PATH, state)
    print(f"Email sent: {subject}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
