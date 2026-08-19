// Tiny typed client for the Reach Copilot FastAPI backend.
// Override the base URL with NEXT_PUBLIC_API_BASE if you run the API elsewhere.

const BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

export type Item = {
  source: string;
  kind: string;
  title: string;
  url: string;
  author: string;
  snippet: string;
  region: string;
  published: string;
  score: number;
  reasons: string[];
  angle: string;
  ts: string;
};

export type Job = {
  id: number;
  status: "new" | "interested" | "applied" | "skipped";
  score: number;
  title: string;
  company: string;
  source: string;
  url: string;
  notes: string;
  first_seen: string;
  region: string;
  published: string;
};

export type Digest = {
  generated: string | null;
  engage: Item[];
  jobs_new: Item[];
  profile_differentiators: string[];
};

export type SourceStatus = Record<
  string,
  { ready: boolean; enabled: boolean; note: string; enable: string }
>;

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

export const api = {
  status: () => req<SourceStatus>("/api/status"),
  digest: () => req<Digest>("/api/digest"),
  jobs: (includeSkipped = false) =>
    req<Job[]>(`/api/jobs?include_skipped=${includeSkipped}`),
  run: (source?: string) =>
    req<{ collected: number; new: number; tracked: number }>(
      `/api/run${source ? `?source=${source}` : ""}`,
      { method: "POST" }
    ),
  updateJob: (id: number, body: { status?: string; note?: string }) =>
    req<{ id: number; updated: boolean }>(`/api/jobs/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
};
