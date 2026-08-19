# -*- coding: utf-8 -*-
"""
Reach Copilot — FastAPI backend.

A thin HTTP layer over the SAME logic the CLI uses (reach.py). It adds no new
business logic — it just exposes run_pipeline / list_jobs / set_job_status over
REST so the Next.js dashboard can call them. This is the payoff of keeping
presentation separate from logic: the "backend" here is ~100 lines of routing.

Run:
    cd reach_copilot/backend
    pip install -r requirements.txt
    uvicorn main:app --reload --port 8000
"""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# reach.py lives one directory up — make it importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import reach  # noqa: E402

app = FastAPI(title="Reach Copilot API", version="1.0.0")

# Allow the Next.js dashboard on ANY localhost port (dev.sh uses 3001, but the
# port varies). Locked to loopback only — this API is personal and local-only,
# never exposed to the network. Using a regex avoids the "works in curl, blocked
# in browser" class of bug when the frontend port changes.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",
    allow_methods=["*"],
    allow_headers=["*"],
)


class JobUpdate(BaseModel):
    status: str | None = None   # new | interested | applied | skipped
    note: str | None = None


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "reach-copilot"}


@app.get("/api/status")
def status() -> dict:
    """Which sources are live + how to enable the rest."""
    return reach.status_report()


@app.post("/api/run")
def run(source: str | None = None, limit: int = 15) -> dict:
    """Trigger a collection run. `source` optional (one of exa/linkedin/…)."""
    if source and source not in reach.SOURCES:
        raise HTTPException(400, f"unknown source '{source}'")
    return reach.run_pipeline(sources=[source] if source else None, limit=limit)


@app.get("/api/digest")
def digest() -> dict:
    """Return the most recent digest (posts to engage + new jobs)."""
    if not reach.DIGEST_JSON.exists():
        return {"generated": None, "engage": [], "jobs_new": [],
                "profile_differentiators": []}
    import json
    return json.loads(reach.DIGEST_JSON.read_text(encoding="utf-8"))


@app.get("/api/jobs")
def jobs(include_skipped: bool = False) -> list[dict]:
    return reach.list_jobs(include_skipped=include_skipped)


@app.patch("/api/jobs/{job_id}")
def update_job(job_id: int, body: JobUpdate) -> dict:
    changed = False
    if body.status is not None:
        if not reach.set_job_status(job_id, body.status):
            raise HTTPException(400, "invalid status or job not found")
        changed = True
    if body.note is not None:
        if not reach.set_job_note(job_id, body.note):
            raise HTTPException(404, "job not found")
        changed = True
    if not changed:
        raise HTTPException(400, "nothing to update (send status and/or note)")
    return {"id": job_id, "updated": True}
