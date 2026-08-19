#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Reach Copilot — a discovery + engagement + job-tracking assistant built on top
of Agent Reach.

Philosophy (borrowed straight from Agent Reach): this tool does NOT auto-post,
auto-comment, or auto-like. Doing that on LinkedIn violates their User Agreement
and is the fastest way to get an account restricted — which destroys the exact
reach you're trying to build. Instead it automates the 90% that is safe and
tedious (finding the right posts / jobs / people, ranking them for YOU, and
drafting *suggested* talking points) and leaves the 10% that matters — the
actual comment / application — as a human, ToS-compliant action you take.

What it does:
  1. COLLECT   fresh AI-engineering posts, jobs, and discussions from Exa,
               LinkedIn, Twitter/X and Reddit — via the same upstream tools
               Agent Reach routes to (mcporter, twitter-cli, opencli/rdt).
  2. RANK      each item against your profile.json (transparent keyword model).
  3. TRACK     jobs in a local SQLite tracker with status (new/applied/skipped).
  4. DIGEST    write digest.md (for you) + digest.json (for an agent to draft
               from) and print a summary.

Design notes:
  - Stdlib only. The tool itself never fails to start; individual sources
    degrade gracefully and tell you how to enable them (same ethos as
    `agent-reach doctor`).
  - Source output schemas are volatile (these upstream tools change often), so
    each adapter parses defensively and falls back to raw text. Verify commands
    on your machine with `agent-reach doctor --json`.

Usage:
    python3 reach.py status                 # which sources are live + how to enable
    python3 reach.py run                     # collect, rank, track, write digest
    python3 reach.py run --source exa        # just one source
    python3 reach.py jobs list               # show tracked jobs
    python3 reach.py jobs apply <id>         # mark a job applied
    python3 reach.py jobs skip <id>          # mark a job skipped
    python3 reach.py jobs note <id> "text"   # attach a note
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

HERE = Path(__file__).resolve().parent
PROFILE_PATH = HERE / "profile.json"
STATE_DIR = HERE / "state"
DB_PATH = STATE_DIR / "reach.db"
DIGEST_MD = HERE / "digest.md"
DIGEST_JSON = HERE / "digest.json"


# ══════════════════════════════════════════════════════════════════════════
# Config
# ══════════════════════════════════════════════════════════════════════════

def load_profile() -> dict:
    if not PROFILE_PATH.exists():
        sys.exit(f"Missing {PROFILE_PATH}. Copy the sample profile.json and edit it.")
    with open(PROFILE_PATH, encoding="utf-8") as f:
        return json.load(f)


def expand_queries(profile: dict) -> list[str]:
    """Fill {location} placeholders; produce one query per location variant."""
    loc = (profile.get("location") or ["Remote"])[0]
    out = []
    for q in profile.get("queries", []):
        out.append(q.replace("{location}", loc))
    # De-dup while preserving order.
    seen, uniq = set(), []
    for q in out:
        if q not in seen:
            seen.add(q)
            uniq.append(q)
    return uniq


# ══════════════════════════════════════════════════════════════════════════
# Normalized item
# ══════════════════════════════════════════════════════════════════════════

@dataclass
class Item:
    source: str                       # exa | linkedin | twitter | reddit
    kind: str                         # post | job | discussion
    title: str
    url: str
    author: str = ""
    snippet: str = ""
    region: str = ""                                    # India | Canada | UAE | ""
    published: str = ""                                 # ISO date (YYYY-MM-DD) or ""
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)   # why it ranked
    angle: str = ""                                     # suggested talking point
    ts: str = ""

    @property
    def key(self) -> str:
        return hashlib.sha1((self.url or self.title).encode("utf-8")).hexdigest()


# ══════════════════════════════════════════════════════════════════════════
# Source availability  (mirrors `agent-reach doctor`)
# ══════════════════════════════════════════════════════════════════════════

def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _mcporter_servers() -> set[str]:
    """Names of MCP servers configured in mcporter (e.g. 'exa', 'linkedin')."""
    path = os.path.expanduser("~/.mcporter/mcporter.json")
    try:
        with open(path, encoding="utf-8") as f:
            return set((json.load(f).get("mcpServers") or {}).keys())
    except (OSError, ValueError):
        return set()


def run_cmd(args: list[str], timeout: int = 45) -> tuple[int, str, str]:
    """Run a command, capture output, never raise."""
    try:
        p = subprocess.run(
            args, capture_output=True, encoding="utf-8",
            errors="replace", timeout=timeout,
        )
        return p.returncode, p.stdout or "", p.stderr or ""
    except FileNotFoundError:
        return 127, "", "not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as e:
        return 1, "", str(e)


def source_status() -> dict[str, dict]:
    """Per-source readiness + the exact command to enable it."""
    st: dict[str, dict] = {}
    st["exa"] = {
        "ready": have("mcporter"),
        "enable": "npm install -g mcporter && "
                  "mcporter config add exa https://mcp.exa.ai/mcp --scope home",
        "note": "Semantic web search (finds posts + articles). No API key.",
    }
    st["remotive"] = {
        "ready": True,
        "enable": "Zero-config — public API.",
        "note": "Fresh remote jobs with real publication dates. Public API, no key.",
    }
    st["greenhouse"] = {
        "ready": True,
        "enable": "List company board tokens under `ats.greenhouse` in profile.json.",
        "note": "Live roles straight from company Greenhouse boards. Public API.",
    }
    # Optional personal sources (LinkedIn etc.) live in ./local and register
    # themselves here when present — kept out of the public repo by design.
    st.update(_LOCAL_STATUS)
    return st


# ══════════════════════════════════════════════════════════════════════════
# Sources.  Each returns (items, note). Defensive parsing throughout.
# ══════════════════════════════════════════════════════════════════════════

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _coerce_list(obj: Any) -> list:
    """MCP tool results arrive in many shapes; dig out the list of results."""
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for k in ("results", "data", "items", "content", "jobs", "tweets", "posts"):
            v = obj.get(k)
            if isinstance(v, list):
                return v
        # mcporter often wraps the tool result in {"content":[{"type":"text","text":"..."}]}
        content = obj.get("content")
        if isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    try:
                        return _coerce_list(json.loads(c.get("text", "")))
                    except Exception:
                        pass
    return []


def _parse_exa_text(out: str) -> list[dict]:
    """mcporter renders MCP results as text blocks, not JSON:

        Title: ...
        URL: ...
        Published: ...
        Author: ...
        Highlights:
        ...body...

    New records start at each `Title:`. Parse that into result dicts.
    """
    records: list[dict] = []
    cur: dict | None = None
    in_body = False
    for line in out.splitlines():
        if line.startswith("Title:"):
            if cur:
                records.append(cur)
            cur = {"title": line[6:].strip(), "url": "", "author": "",
                   "published": "", "_body": []}
            in_body = False
        elif cur is None:
            continue
        elif line.startswith("URL:"):
            cur["url"] = line[4:].strip()
        elif line.startswith("Author:"):
            cur["author"] = line[7:].strip()
        elif line.startswith("Published:"):
            cur["published"] = line[10:].strip()
        elif line.startswith("Highlights:"):
            in_body = True
        elif in_body:
            t = line.strip()
            if t and t != "...":
                cur["_body"].append(t)
    if cur:
        records.append(cur)
    for r in records:
        r["text"] = " ".join(r.pop("_body", []))[:400]
    return records


_LI_SUBDOMAIN_REGION = {"in.linkedin.": "India", "ca.linkedin.": "Canada",
                        "ae.linkedin.": "UAE"}
_ACTIVITY_RE = re.compile(r"activity[-:](\d{17,20})")


def _linkedin_post_date(url: str) -> str:
    """Decode a LinkedIn post's exact date from its activity-<id> (snowflake:
    top 41 bits are ms since Unix epoch). Reliable even when Exa gives no date."""
    m = _ACTIVITY_RE.search(url)
    if not m:
        return ""
    try:
        ts = (int(m.group(1)) >> 22) / 1000
        return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
    except (ValueError, OverflowError, OSError):
        return ""


def _parse_published(s: str) -> str:
    """Normalize Exa's 'Published' to an ISO date (YYYY-MM-DD), or ''."""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", (s or "").strip())
    return m.group(1) if m else ""


def _parse_epoch_or_iso(v) -> str:
    """LinkedIn job feeds date posts as epoch ms (listed_at). Accept epoch or ISO."""
    if v is None:
        return ""
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit()):
        n = int(v)
        if n > 10_000_000_000:          # milliseconds → seconds
            n //= 1000
        try:
            return datetime.fromtimestamp(n, timezone.utc).date().isoformat()
        except (ValueError, OverflowError, OSError):
            return ""
    return _parse_published(str(v))


def _resolve_published(url: str, exa_published: str) -> str:
    return _linkedin_post_date(url) or _parse_published(exa_published)


def _age_days(iso: str):
    """Whole days since an ISO date, or None if unknown/unparseable."""
    if not iso:
        return None
    try:
        y, m, d = (int(x) for x in iso.split("-")[:3])
        return (datetime.now(timezone.utc).date() - datetime(y, m, d).date()).days
    except (ValueError, TypeError):
        return None


def _classify_kind(url: str, title: str) -> str:
    """LinkedIn URLs are self-describing: /jobs/ vs /posts/ (activity feed)."""
    u = url.lower()
    if "/jobs/" in u or "jobs/view" in u or "/jobs-" in u:
        return "job"
    if "/posts/" in u or "activity-" in u or "/pulse/" in u:
        return "post"
    return "job" if _looks_like_job(url, title) else "post"


def _detect_region(url: str, text: str, profile: dict, fallback: str = "") -> str:
    """LinkedIn country subdomains are the strongest signal; else scan text."""
    u = url.lower()
    for sub, reg in _LI_SUBDOMAIN_REGION.items():
        if sub in u:
            return reg
    hay = f"{url} {text}".lower()
    for reg, terms in profile.get("regions", {}).items():
        for t in terms.split():
            if len(t) > 2 and t.lower() in hay:
                return reg
    return fallback


def _build_exa_queries(profile: dict) -> list[tuple[str, str]]:
    """Return (query, region_hint) specs: general web + per-region LinkedIn
    jobs + LinkedIn posts to engage with."""
    specs: list[tuple[str, str]] = []
    loc0 = (profile.get("location") or ["Remote"])[0]
    for q in profile.get("queries", []):                       # general coverage
        specs.append((q.replace("{location}", loc0), ""))
    li_titles = (profile.get("linkedin_titles")
                 or profile.get("target_titles", []))[:3]
    for region, terms in profile.get("regions", {}).items():   # LinkedIn jobs × region
        for title in li_titles:
            specs.append((f"LinkedIn jobs {title} in {terms}", region))
    for topic in profile.get("engage_topics", []):             # LinkedIn posts to engage
        specs.append((f"LinkedIn post {topic} — hiring or technical discussion", ""))
    return specs


def _parse_mcporter(out: str, fallback_q: str) -> list[dict]:
    if "Title:" in out and "URL:" in out:
        return _parse_exa_text(out)
    try:
        return _coerce_list(json.loads(out))
    except Exception:
        return [{"url": m.group(0).rstrip(".,)"), "title": fallback_q}
                for m in re.finditer(r"https?://\S+", out)]


def src_exa(profile: dict, queries: list[str]) -> tuple[list[Item], str]:
    if not have("mcporter"):
        return [], "mcporter not installed"
    n = str(profile["sources"]["exa"].get("results_per_query", 8))
    li_focus = profile["sources"]["exa"].get("linkedin_focus", False)
    recency_days = profile["sources"]["exa"].get("recency_days", 45)
    # Bias Exa toward recent pages (not strictly enforced, but it helps).
    start_date = (datetime.now(timezone.utc).date()
                  - timedelta(days=recency_days)).isoformat()
    items: list[Item] = []
    li_count = 0
    for q, region_hint in _build_exa_queries(profile):
        code, out, _ = run_cmd(
            ["mcporter", "call", "exa.web_search_exa", f"query={q}",
             f"numResults={n}", f"startPublishedDate={start_date}"],
            timeout=60,
        )
        if code != 0:
            continue
        for r in _parse_mcporter(out, q):
            if not isinstance(r, dict):
                continue
            url = r.get("url") or r.get("id") or ""
            if not url:
                continue
            title = (r.get("title") or r.get("text", "")[:120] or url).strip()
            snippet = (r.get("text") or r.get("snippet") or r.get("summary") or "")[:400].strip()
            is_li = "linkedin.com" in url.lower()
            # In LinkedIn-focus mode, keep LinkedIn results + real jobs only.
            if li_focus and not is_li and not _looks_like_job(url, title):
                continue
            if is_li:
                li_count += 1
            items.append(Item(
                "linkedin" if is_li else "web",
                _classify_kind(url, title),
                title, url,
                author=str(r.get("author", "")).replace("N/A", "").strip(),
                snippet=snippet,
                region=_detect_region(url, f"{title} {snippet}", profile, region_hint),
                published=_resolve_published(url, r.get("published", "")),
                ts=_now(),
            ))
    return items, f"{len(items)} items ({li_count} LinkedIn)"


# Representative search location per region for the LinkedIn jobs API.
def _http_json(url: str, timeout: int = 30):
    """GET JSON from a public API. Returns parsed data or None (never raises)."""
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "reach-copilot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def src_remotive(profile: dict, queries: list[str]) -> tuple[list[Item], str]:
    """Fresh remote jobs from Remotive's public API (real publication dates)."""
    import urllib.parse
    titles = (profile.get("linkedin_titles") or profile.get("target_titles", []))[:4]
    seen, items = set(), []
    for title in titles:
        q = urllib.parse.urlencode({"search": title, "limit": 12})
        data = _http_json(f"https://remotive.com/api/remote-jobs?{q}")
        for j in (data or {}).get("jobs", []):
            url = j.get("url") or ""
            if not url or url in seen:
                continue
            seen.add(url)
            items.append(Item(
                "remotive", "job", j.get("title") or title, url,
                author=j.get("company_name", ""),
                snippet=(j.get("candidate_required_location") or "") + " · remote",
                region="Remote",
                published=_parse_published(j.get("publication_date", "")),
                ts=_now()))
    return items, f"{len(items)} remote jobs"


def src_greenhouse(profile: dict, queries: list[str]) -> tuple[list[Item], str]:
    """Live roles from company Greenhouse boards (public board API)."""
    companies = (profile.get("ats") or {}).get("greenhouse", [])
    kw = [k.lower() for k in
          (profile.get("linkedin_titles") or []) + ["ai", "ml", "llm", "machine learning"]]
    items = []
    for co in companies:
        data = _http_json(
            f"https://boards-api.greenhouse.io/v1/boards/{co}/jobs?content=true")
        for j in (data or {}).get("jobs", []):
            title = j.get("title", "")
            if not any(k in title.lower() for k in kw):
                continue
            url = j.get("absolute_url", "")
            loc = (j.get("location") or {}).get("name", "")
            items.append(Item(
                "greenhouse", "job", title, url, author=co.replace("-", " ").title(),
                snippet=loc,
                region=_detect_region(url, f"{title} {loc}", profile, ""),
                published=_parse_published(j.get("updated_at") or j.get("first_published", "")),
                ts=_now()))
    return items, f"{len(items)} roles from {len(companies)} boards"


SOURCES = {
    "exa": src_exa,
    "remotive": src_remotive,
    "greenhouse": src_greenhouse,
}

# ── Optional personal sources live in ./local (gitignored) and register
#    themselves here. Kept out of the public repo by design. ──
_LOCAL_STATUS: dict[str, dict] = {}


def _load_local_sources() -> None:
    local_dir = HERE / "local"
    if not local_dir.is_dir():
        return
    import importlib.util
    for path in sorted(local_dir.glob("*.py")):
        try:
            spec = importlib.util.spec_from_file_location(f"_local_{path.stem}", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "register"):
                mod.register(SOURCES, _LOCAL_STATUS)
        except Exception:
            pass


_load_local_sources()


def _looks_like_job(url: str, title: str) -> bool:
    hay = f"{url} {title}".lower()
    return any(s in hay for s in (
        "/jobs/", "greenhouse.io", "lever.co", "ashbyhq", "workable",
        "linkedin.com/jobs", "boards.", "careers", "wellfound", "ycombinator.com/jobs",
    ))


# ══════════════════════════════════════════════════════════════════════════
# Ranking — a transparent bag-of-words relevance model
# ══════════════════════════════════════════════════════════════════════════

WEIGHTS = {"high": 3.0, "med": 1.5, "low": 0.5}


def score_item(item: Item, profile: dict) -> None:
    text = f"{item.title} {item.snippet} {item.author}".lower()
    score, reasons = 0.0, []

    for tier, words in profile.get("keywords", {}).items():
        w = WEIGHTS.get(tier, 1.0)
        for kw in words:
            if kw.lower() in text:
                score += w
                if tier == "high":
                    reasons.append(kw)

    for title in profile.get("target_titles", []):
        if title.lower() in text:
            score += 4.0
            reasons.append(f"title:{title}")

    for neg in profile.get("negative", []):
        if neg.lower() in text:
            score -= 5.0
            reasons.append(f"-{neg}")

    # Jobs are the primary goal → nudge them up.
    if item.kind == "job":
        score += 2.0
    # A LinkedIn URL is directly engageable/applyable → prefer it.
    if item.source == "linkedin":
        score += 2.0
        reasons.append("LinkedIn")
    # Region relevance (India / Canada / UAE are all wanted).
    if item.region:
        score += 1.5
        reasons.append(item.region)
    else:
        for loc in profile.get("location", []):
            if loc.lower() in text:
                score += 1.0
                break

    # Recency — the whole point: fresh floats up, stale sinks (but is kept).
    age = _age_days(item.published)
    if age is not None:
        if age <= 3:
            score += 6.0; reasons.insert(0, f"🆕 {age}d")
        elif age <= 7:
            score += 4.0; reasons.insert(0, f"🆕 {age}d")
        elif age <= 14:
            score += 2.0; reasons.insert(0, f"{age}d")
        elif age <= 30:
            reasons.append(f"{age}d")
        elif age <= 90:
            score -= 3.0; reasons.append(f"{age}d old")
        else:
            score -= 6.0; reasons.append(f"{age}d old")

    item.score = round(score, 1)
    item.reasons = reasons[:7]


def suggest_angle(item: Item, profile: dict) -> str:
    """Template-based talking point (no LLM). Picks the differentiator whose
    theme best matches the item, so a comment/application sounds like YOU.
    Use `--draft` (see README) to upgrade these to full LLM-written drafts."""
    diffs = profile.get("differentiators", [])
    text = f"{item.title} {item.snippet}".lower()
    themes = [
        (("agent", "agentic", "langgraph", "orchestr"), 0),
        (("voice", "retell", "call", "speech", "whisper"), 1),
        (("hipaa", "clinical", "healthcare", "phi", "compliance", "emr"), 2),
        (("research", "paper", "diagnostic", "science"), 3),
        (("fine-tun", "soap", "note", "training"), 4),
    ]
    for keys, idx in themes:
        if any(k in text for k in keys) and idx < len(diffs):
            return diffs[idx]
    return diffs[0] if diffs else ""


# ══════════════════════════════════════════════════════════════════════════
# State: SQLite (dedup + job tracker)
# ══════════════════════════════════════════════════════════════════════════

def db() -> sqlite3.Connection:
    STATE_DIR.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, first_seen TEXT)")
    con.execute("""CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        url TEXT UNIQUE, title TEXT, company TEXT, source TEXT,
        score REAL, first_seen TEXT, status TEXT DEFAULT 'new', notes TEXT DEFAULT '',
        region TEXT DEFAULT '', published TEXT DEFAULT '')""")
    # Migration: add columns to older DBs that predate them.
    cols = [r[1] for r in con.execute("PRAGMA table_info(jobs)")]
    if "region" not in cols:
        con.execute("ALTER TABLE jobs ADD COLUMN region TEXT DEFAULT ''")
    if "published" not in cols:
        con.execute("ALTER TABLE jobs ADD COLUMN published TEXT DEFAULT ''")
    con.commit()
    return con


def filter_new(con: sqlite3.Connection, items: list[Item]) -> list[Item]:
    fresh = []
    for it in items:
        row = con.execute("SELECT 1 FROM seen WHERE key=?", (it.key,)).fetchone()
        if row is None:
            con.execute("INSERT OR IGNORE INTO seen (key, first_seen) VALUES (?,?)",
                        (it.key, _now()))
            fresh.append(it)
    con.commit()
    return fresh


def track_jobs(con: sqlite3.Connection, items: list[Item]) -> int:
    added = 0
    for it in items:
        if it.kind != "job":
            continue
        try:
            cur = con.execute(
                "INSERT OR IGNORE INTO jobs "
                "(url,title,company,source,score,first_seen,region,published) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (it.url, it.title, it.author, it.source, it.score, _now(),
                 it.region, it.published))
            added += cur.rowcount
        except sqlite3.Error:
            pass
    con.commit()
    return added


# ══════════════════════════════════════════════════════════════════════════
# Digest
# ══════════════════════════════════════════════════════════════════════════

def write_digest(engage: list[Item], jobs_new: list[Item], profile: dict,
                 status: dict, notes: dict) -> None:
    day = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"# Reach digest — {day}", ""]

    # Setup hints for inactive sources.
    inactive = [(s, d) for s, d in status.items()
                if not d["ready"] and profile["sources"].get(s, {}).get("enabled")]
    if inactive:
        lines.append("> **Inactive sources** (enable to widen your reach):")
        for s, d in inactive:
            lines.append(f"> - **{s}** — `{d['enable']}`")
        lines.append("")

    lines.append("## 💬 Posts to engage (ranked — comment in YOUR words)")
    lines.append("")
    if not engage:
        lines.append("_No new posts this run. Enable more sources above, or run again later._")
    for i, it in enumerate(engage, 1):
        reasons = f" · matched: {', '.join(it.reasons)}" if it.reasons else ""
        lines += [
            f"### {i}. [{it.title}]({it.url})",
            f"`{it.source}` · score **{it.score}**{reasons}",
            f"> {it.snippet[:280]}" if it.snippet else "",
            f"**Your angle:** {it.angle}" if it.angle else "",
            "",
        ]

    lines.append("## 🎯 New jobs (tracked — see `jobs list`)")
    lines.append("")
    if not jobs_new:
        lines.append("_No new jobs this run._")
    for it in jobs_new:
        tag = f"[{it.region}] " if it.region else ""
        plat = "🔗LinkedIn " if it.source == "linkedin" else ""
        age = _age_days(it.published)
        fresh = (f" · 🆕 {age}d" if age is not None and age <= 7
                 else (f" · {age}d" if age is not None else ""))
        lines.append(f"- {plat}{tag}**{it.title}** · score {it.score}{fresh} · [open]({it.url})")
        if it.angle:
            lines.append(f"  - Pitch: {it.angle}")
    lines.append("")

    lines.append("---")
    lines.append("_Collection notes: " + "; ".join(f"{k}={v}" for k, v in notes.items()) + "_")
    DIGEST_MD.write_text("\n".join(l for l in lines if l is not None) + "\n", encoding="utf-8")

    payload = {
        "generated": _now(),
        "engage": [asdict(i) for i in engage],
        "jobs_new": [asdict(i) for i in jobs_new],
        "profile_differentiators": profile.get("differentiators", []),
    }
    DIGEST_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


# ══════════════════════════════════════════════════════════════════════════
# Reusable API — used by BOTH the CLI below and the FastAPI backend.
# (This is the "backend logic barely changes" boundary: presentation is
#  separate from these pure-ish functions that return plain data.)
# ══════════════════════════════════════════════════════════════════════════

def run_pipeline(sources: list[str] | None = None, limit: int = 15,
                 write: bool = True) -> dict:
    """Collect → score → dedup → track. Returns plain dicts (JSON-ready).

    Silent (no printing) so an API can call it. `sources=None` runs every
    enabled+ready source; pass a subset to restrict.
    """
    profile = load_profile()
    queries = expand_queries(profile)
    status = source_status()

    which = sources if sources else list(SOURCES)
    all_items: list[Item] = []
    notes: dict[str, str] = {}
    for name in which:
        if name not in SOURCES:
            notes[name] = "unknown source"
            continue
        if not profile["sources"].get(name, {}).get("enabled"):
            notes[name] = "disabled"
            continue
        if not status[name]["ready"]:
            notes[name] = "not ready"
            continue
        items, note = SOURCES[name](profile, queries)
        notes[name] = note
        all_items.extend(items)

    return ingest_items(all_items, profile=profile, limit=limit, write=write,
                        status=status, notes=notes)


def ingest_items(items: list[Item], *, profile: dict | None = None, limit: int = 15,
                 write: bool = True, status: dict | None = None,
                 notes: dict | None = None) -> dict:
    """Score → dedup → track → (optionally) write the digest for a list of Items.

    The single funnel every collector goes through — run_pipeline uses it, and so
    can any external collector (it takes already-built Items and needs nothing
    source-specific)."""
    profile = profile or load_profile()
    notes = notes or {}
    con = db()
    for it in items:
        score_item(it, profile)
        it.angle = suggest_angle(it, profile)

    fresh = filter_new(con, items)
    fresh.sort(key=lambda x: x.score, reverse=True)
    added = track_jobs(con, fresh)
    engage = [i for i in fresh if i.kind in ("post", "discussion")][:limit]
    jobs_new = [i for i in fresh if i.kind == "job"][:limit]

    if write:
        write_digest(engage, jobs_new, profile, status or source_status(), notes)
    con.close()

    return {
        "collected": len(items),
        "new": len(fresh),
        "tracked": added,
        "engage": [asdict(i) for i in engage],
        "jobs_new": [asdict(i) for i in jobs_new],
        "notes": notes,
    }


def status_report() -> dict:
    """Source readiness + enabled flag, JSON-ready."""
    profile = load_profile()
    out = {}
    for name, d in source_status().items():
        out[name] = {**d, "enabled": profile["sources"].get(name, {}).get("enabled", False)}
    return out


_JOB_COLS = ["id", "status", "score", "title", "company", "source",
             "url", "notes", "first_seen", "region", "published"]
_VALID_STATUS = {"new", "interested", "applied", "skipped"}


def list_jobs(include_skipped: bool = False) -> list[dict]:
    con = db()
    q = f"SELECT {','.join(_JOB_COLS)} FROM jobs"
    if not include_skipped:
        q += " WHERE status != 'skipped'"
    # applied first, then by score — so the board reads top-to-bottom sensibly.
    q += " ORDER BY (status != 'applied'), score DESC"
    rows = con.execute(q).fetchall()
    con.close()
    return [dict(zip(_JOB_COLS, r)) for r in rows]


def set_job_status(job_id: int, status: str) -> bool:
    if status not in _VALID_STATUS:
        return False
    con = db()
    cur = con.execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
    con.commit()
    con.close()
    return cur.rowcount > 0


def set_job_note(job_id: int, text: str) -> bool:
    con = db()
    cur = con.execute("UPDATE jobs SET notes=? WHERE id=?", (text, job_id))
    con.commit()
    con.close()
    return cur.rowcount > 0


# ══════════════════════════════════════════════════════════════════════════
# Commands
# ══════════════════════════════════════════════════════════════════════════

def cmd_status(_args) -> None:
    profile = load_profile()
    st = source_status()
    print("Reach Copilot — source status\n" + "=" * 40)
    for name, d in st.items():
        enabled = profile["sources"].get(name, {}).get("enabled", False)
        mark = "✅ ready" if d["ready"] else "○ needs setup"
        if not enabled:
            mark += " (disabled in profile.json)"
        print(f"\n{name:10} {mark}")
        print(f"           {d['note']}")
        if not d["ready"]:
            print(f"           enable: {d['enable']}")
    print("\nTip: `python3 reach.py run` uses whatever is ready and skips the rest.")


def cmd_run(args) -> None:
    which = [args.source] if args.source else list(SOURCES)
    print(f"→ collecting from: {', '.join(which)} ...", flush=True)
    r = run_pipeline(sources=[args.source] if args.source else None, limit=args.limit)
    print("\n" + "=" * 40)
    print(f"Collected {r['collected']} items ({r['new']} new after dedup).")
    print(f"  {len(r['engage'])} posts to engage · {len(r['jobs_new'])} new jobs "
          f"(+{r['tracked']} tracked)")
    for k, v in r["notes"].items():
        print(f"    {k:10} {v}")
    print(f"\nWrote {DIGEST_MD.name} and {DIGEST_JSON.name}")


def cmd_jobs(args) -> None:
    if args.action == "list":
        jobs = list_jobs()
        if not jobs:
            print("No jobs tracked yet. Run `python3 reach.py run`.")
            return
        for j in jobs:
            print(f"[{j['id']:>3}] {j['status']:8} {j['score']:>5}  "
                  f"{j['title'][:55]:55}  {(j['company'] or '')[:22]}")
            print(f"       {j['url']}")
    elif args.action in ("apply", "skip", "interested"):
        new_status = {"apply": "applied", "skip": "skipped",
                      "interested": "interested"}[args.action]
        ok = set_job_status(args.id, new_status)
        print(f"Job {args.id} → {new_status}" if ok else f"No job with id {args.id}")
    elif args.action == "note":
        ok = set_job_note(args.id, args.text)
        print(f"Note saved on job {args.id}" if ok else f"No job with id {args.id}")


def main() -> None:
    p = argparse.ArgumentParser(prog="reach", description="Reach Copilot — discover, rank, track. Never auto-engages.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show which sources are live and how to enable the rest")

    pr = sub.add_parser("run", help="Collect, rank, track, write digest")
    pr.add_argument("--source", choices=list(SOURCES), help="Only run one source")
    pr.add_argument("--limit", type=int, default=15, help="Max items per section")

    pj = sub.add_parser("jobs", help="Job tracker")
    js = pj.add_subparsers(dest="action", required=True)
    js.add_parser("list")
    for act in ("apply", "skip", "interested"):
        sp = js.add_parser(act)
        sp.add_argument("id", type=int)
    spn = js.add_parser("note")
    spn.add_argument("id", type=int)
    spn.add_argument("text")

    args = p.parse_args()
    if args.cmd == "status":
        cmd_status(args)
    elif args.cmd == "run":
        cmd_run(args)
    elif args.cmd == "jobs":
        cmd_jobs(args)


if __name__ == "__main__":
    main()
