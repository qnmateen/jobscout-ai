"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type Digest, type Job, type SourceStatus } from "./lib/api";

export default function Dashboard() {
  const [status, setStatus] = useState<SourceStatus>({});
  const [digest, setDigest] = useState<Digest | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [region, setRegion] = useState<string>("All");
  const [sort, setSort] = useState<"best" | "new">("best");

  const REGIONS = ["All", "India", "Canada", "UAE"];

  // Days since an ISO date, or null.
  const ageDays = (published: string): number | null => {
    if (!published) return null;
    const d = Math.floor((Date.now() - new Date(published).getTime()) / 86400000);
    return Number.isFinite(d) && d >= 0 ? d : null;
  };
  const freshness = (published: string) => {
    const a = ageDays(published);
    if (a === null) return null;
    if (a <= 7) return <span className="tag new">NEW · {a}d</span>;
    if (a <= 21) return <span className="tag age">{a}d</span>;
    return <span className="tag old">{published}</span>;
  };
  const byNewest = <T extends { published: string }>(arr: T[]): T[] =>
    sort === "best"
      ? arr
      : [...arr].sort(
          (x, y) => (Date.parse(y.published) || 0) - (Date.parse(x.published) || 0)
        );

  const refresh = useCallback(async () => {
    try {
      setError(null);
      const [s, d, j] = await Promise.all([api.status(), api.digest(), api.jobs()]);
      setStatus(s);
      setDigest(d);
      setJobs(j);
    } catch (e) {
      setError(
        "Can't reach the API. Start it with:  cd backend && uvicorn main:app --port 8000"
      );
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  async function runCollection() {
    setRunning(true);
    try {
      await api.run();
      await refresh();
    } catch {
      setError("Run failed — is the backend up?");
    } finally {
      setRunning(false);
    }
  }

  async function setJobStatus(id: number, s: Job["status"]) {
    // optimistic update
    setJobs((prev) => prev.map((j) => (j.id === id ? { ...j, status: s } : j)));
    try {
      await api.updateJob(id, { status: s });
    } catch {
      refresh();
    }
  }

  const readyCount = Object.values(status).filter((s) => s.ready).length;
  const inRegion = (r: string) => region === "All" || r === region;
  const visibleJobs = byNewest(jobs.filter((j) => inRegion(j.region)));
  const visiblePosts = byNewest((digest?.engage ?? []).filter((p) => inRegion(p.region)));

  const tags = (source: string, r: string) => (
    <>
      {source === "linkedin" && <span className="tag li">in</span>}
      {r && <span className="tag reg">{r}</span>}
    </>
  );

  return (
    <div className="wrap">
      <header className="top">
        <div className="brand">
          <h1>👁️ Reach Copilot</h1>
          <p>Discover &amp; rank AI-engineering posts and jobs. You engage — it never auto-posts.</p>
        </div>
        <button className="btn" onClick={runCollection} disabled={running}>
          {running ? "Collecting…" : "Run collection"}
        </button>
      </header>

      <div className="pills">
        {Object.entries(status).map(([name, s]) => (
          <span className="pill" key={name} title={s.ready ? s.note : s.enable}>
            <span className={`dot ${s.ready ? "on" : "off"}`} />
            {name}
            {!s.ready && " · setup"}
          </span>
        ))}
        {readyCount === 0 && <span className="pill">no live sources yet</span>}
      </div>

      {error && <div className="note">{error}</div>}

      <div className="filters">
        <span className="flabel">Region:</span>
        {REGIONS.map((r) => (
          <button
            key={r}
            className={`fbtn ${region === r ? "on" : ""}`}
            onClick={() => setRegion(r)}
          >
            {r}
          </button>
        ))}
        <span className="flabel" style={{ marginLeft: 16 }}>Sort:</span>
        <button className={`fbtn ${sort === "best" ? "on" : ""}`} onClick={() => setSort("best")}>
          Best match
        </button>
        <button className={`fbtn ${sort === "new" ? "on" : ""}`} onClick={() => setSort("new")}>
          Newest
        </button>
      </div>

      <div className="grid">
        {/* ── Posts to engage ── */}
        <div className="col">
          <h2>💬 Posts to engage ({visiblePosts.length})</h2>
          {visiblePosts.length === 0 && (
            <div className="empty">
              No posts here. Click <b>Run collection</b>, or switch region.
            </div>
          )}
          {visiblePosts.map((it) => (
            <div className="card" key={it.url}>
              <div className="row">
                <a className="title" href={it.url} target="_blank" rel="noreferrer">
                  {it.title}
                </a>
                <span className="score">{it.score}</span>
              </div>
              <div className="meta">
                {freshness(it.published)}
                {tags(it.source, it.region)}
                {it.source}
                {it.author ? ` · ${it.author}` : ""}
              </div>
              {it.snippet && <div className="snippet">{it.snippet}</div>}
              {it.reasons?.length > 0 && (
                <div className="chips">
                  {it.reasons.map((r) => (
                    <span className="chip" key={r}>
                      {r}
                    </span>
                  ))}
                </div>
              )}
              {it.angle && <div className="angle">🎯 Your angle: {it.angle}</div>}
            </div>
          ))}
        </div>

        {/* ── Job tracker ── */}
        <div className="col">
          <h2>🎯 Jobs ({visibleJobs.length})</h2>
          {visibleJobs.length === 0 && (
            <div className="empty">No tracked jobs here. Run a collection or switch region.</div>
          )}
          {visibleJobs.map((j) => (
            <div className="card" key={j.id}>
              <div className="row">
                <a className="title" href={j.url} target="_blank" rel="noreferrer">
                  {j.title}
                </a>
                <span className={`badge ${j.status}`}>{j.status}</span>
              </div>
              <div className="meta">
                {freshness(j.published)}
                {tags(j.source, j.region)}
                score {j.score} · {j.source}
                {j.company && j.company !== "N/A" ? ` · ${j.company}` : ""}
              </div>
              <div className="jobactions">
                <button onClick={() => setJobStatus(j.id, "interested")}>★ Interested</button>
                <button onClick={() => setJobStatus(j.id, "applied")}>✓ Applied</button>
                <button onClick={() => setJobStatus(j.id, "skipped")}>✕ Skip</button>
              </div>
            </div>
          ))}
        </div>
      </div>

      <p className="safe">
        Reach Copilot fetches &amp; ranks only. It never comments, likes, or connects on your
        behalf — that keeps your account safe. You engage manually.
      </p>
    </div>
  );
}
