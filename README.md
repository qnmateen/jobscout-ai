<h1 align="center">🎯 Reach Copilot</h1>

<p align="center"><strong>An AI-job & content discovery dashboard for AI engineers.</strong></p>

<p align="center">
Finds fresh AI-engineering jobs across the web, ranks them against <em>your</em> profile,
tracks your applications, and drafts talking points — so you spend your time applying and
engaging, not hunting. It discovers; <strong>you</strong> engage. It never auto-posts.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT">
  <img src="https://img.shields.io/badge/Python-3.10+-green.svg" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/stack-FastAPI%20%2B%20Next.js-black.svg" alt="stack">
</p>

---

## Why

AI-engineering roles are scattered across dozens of job boards and refresh constantly. Manually
checking them is a daily grind. Reach Copilot pulls from multiple **public, ToS-friendly APIs**,
scores every result against your keywords/differentiators, tags freshness and region, and gives you
a ranked feed + a clickable job board — updated on demand.

Built on the **capability-router pattern** from the trending
[Agent Reach](https://github.com/Panniantong/agent-reach) project (pluggable sources, health-checks,
graceful degradation) — turned into a concrete, human-facing product with a ranking engine, a
database, and a dashboard.

## Features

- 🔎 **Multi-source discovery** — Remotive, company Greenhouse boards, and Exa semantic search, behind one interface.
- 🧮 **Transparent ranking** — a tunable keyword model (no black box) scores each result to your profile; see exactly *why* something ranked.
- 🆕 **Freshness first** — real publication dates, `NEW` badges, and a Newest/Best-match sort. Most results are days old, not weeks.
- 🌍 **Region tagging & filter** — India / Canada / UAE / Remote / wherever you configure.
- 🎯 **Job tracker** — SQLite-backed board with `interested / applied / skipped` status.
- 💬 **Suggested talking points** — each result is tagged with the differentiator from your profile that's most relevant, so your (manual) outreach sounds like you.
- 🖥️ **Dashboard** — Next.js UI over a FastAPI backend; or use the pure-Python CLI.
- 🔌 **Pluggable** — add a source in ~30 lines; drop private/experimental sources into a gitignored `local/`.
- 🛡️ **Ethical by design** — read-only. It fetches and ranks; it never comments, likes, or connects on your behalf.

## Sources (all public, no scraping)

| Source | What | Auth |
|---|---|---|
| **Remotive** | Fresh remote jobs w/ publication dates | none (public API) |
| **Greenhouse** | Live roles from company boards you list | none (public board API) |
| **Exa** | Semantic web search for posts & articles | free MCP, no key |

## Quickstart

```bash
git clone https://github.com/<you>/reach-copilot && cd reach-copilot
cp profile.example.json profile.json        # edit with your keywords + target titles

# CLI
python3 reach.py run          # collect + rank + track
python3 reach.py jobs list    # your tracked jobs
open digest.md                # ranked feed

# Dashboard (optional)
pip install -r backend/requirements.txt
cd frontend && npm install && cd ..
./dev.sh                       # backend :8000 + dashboard :3001
```

No dependencies for the core CLI — pure Python 3.10+ stdlib. Sources that aren't configured are
skipped with a hint (the health-check pattern), so it always runs.

## Architecture

```
Next.js dashboard ──HTTP──▶ FastAPI (backend/) ──imports──▶ reach.py
  region + freshness UI       /api/run /api/jobs            sources → rank → SQLite
  job board + sort            /api/digest /api/status        one ingest funnel
```

- `reach.py` — sources, ranking, dedup, SQLite tracker, digest (stdlib only).
- `backend/` — thin FastAPI wrapper (no business logic; just exposes `reach.py`).
- `frontend/` — Next.js 14 dashboard.
- `local/` — *gitignored* — optional personal/experimental sources.

## Configuration

Everything is in `profile.json` (copy from `profile.example.json`):
`keywords` (weighted relevance), `target_titles`, `negative` (kill-words), `differentiators`
(your credibility spikes), `regions`, and `ats.greenhouse` (company board tokens).

## Roadmap

- More clean sources: Lever, Ashby, Hacker News "Who's hiring", RSS.
- LLM-drafted outreach (bring your own key).
- Saved searches + email digest.

## Credits

Design inspiration: [Agent Reach](https://github.com/Panniantong/agent-reach) ·
Search: [Exa](https://exa.ai) · Jobs: [Remotive](https://remotive.com), [Greenhouse](https://www.greenhouse.io).

## License

[MIT](LICENSE)
