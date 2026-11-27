import type { Dashboard } from "./types";

let token: string | null = null;

async function getToken(): Promise<string> {
  if (!token) {
    const r = await fetch("/api/csrf");
    if (!r.ok) throw new Error("could not get a CSRF token (HTTP " + r.status + ")");
    token = (await r.json()).token as string;
  }
  return token;
}

export async function loadDashboard(): Promise<Dashboard> {
  const r = await fetch("/api/dashboard");
  if (!r.ok) throw new Error("backend answered HTTP " + r.status);
  return r.json();
}

export async function post(path: string, body: unknown = {}): Promise<{ ok: boolean; message: string }> {
  try {
    const t = await getToken();
    const r = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": t },
      body: JSON.stringify(body),
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) return { ok: false, message: typeof j.detail === "string" ? j.detail : "HTTP " + r.status };
    if (j.ok === false) return { ok: false, message: String(j.error ?? "the job failed") };
    return { ok: true, message: j.note ?? "done" };
  } catch (e) {
    return { ok: false, message: e instanceof Error ? e.message : "request failed" };
  }
}
