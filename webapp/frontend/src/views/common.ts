import type { Lang } from "../i18n";
import type { Card, Dashboard } from "../types";

export interface ViewProps {
  d: Dashboard;
  lang: Lang;
  go: (tab: string) => void;
  run: (job: string, label: string) => Promise<void>;
  busy: string | null;
  selNews: number | null;
  setSelNews: (id: number | null) => void;
  toast: (ok: boolean, text: string) => void;
  refresh: () => Promise<void>;
}

export const STATE_ORDER = ["CANDIDATE", "CONDITIONAL", "INVALIDATED", "WATCH", "NO TRADE"] as const;

export const STATE_META: Record<string, { icon: string; tone: "ok" | "info" | "warn" | "bad" | "muted"; plain: string }> = {
  CANDIDATE: { icon: "✔", tone: "ok", plain: "Every rule matches right now. Review it, then decide yourself." },
  CONDITIONAL: { icon: "…", tone: "info", plain: "Good news, but the price trigger has not happened yet." },
  INVALIDATED: { icon: "✕", tone: "bad", plain: "The setup triggered, then broke. Do not chase it." },
  WATCH: { icon: "◉", tone: "muted", plain: "Relevant news, but no setup to act on." },
  "NO TRADE": { icon: "⊘", tone: "muted", plain: "Not now: something is missing or blocked." },
};

/** Groups the reasons a card says NO TRADE into a few plain categories. */
export function reasonCategory(why: string): string {
  if (/older than|no usable timestamp/i.test(why)) return "The news is older than 24 hours";
  if (/low confidence/i.test(why)) return "The headline is not clearly about that stock";
  if (/negative/i.test(why)) return "The news reads negative (this tool only plans long trades)";
  if (/STALE|unavailable|feed/i.test(why)) return "Price data was not usable";
  if (/risk check|reward:risk|sizing|BLOCK/i.test(why)) return "The risk check blocked it";
  if (/cutoff/i.test(why)) return "It is past the entry cut-off time";
  return "Other reason";
}

export function groupReasons(cards: Card[]): { reason: string; cards: Card[] }[] {
  const m = new Map<string, Card[]>();
  for (const c of cards) {
    const k = reasonCategory(c.why);
    m.set(k, [...(m.get(k) ?? []), c]);
  }
  return [...m.entries()].map(([reason, cs]) => ({ reason, cards: cs })).sort((a, b) => b.cards.length - a.cards.length);
}

export function countStates(cards: Card[]): Record<string, number> {
  const c: Record<string, number> = {};
  for (const s of STATE_ORDER) c[s] = 0;
  for (const x of cards) c[x.state] = (c[x.state] ?? 0) + 1;
  return c;
}

export function impactLabel(impact: string | undefined | null): { text: string; tone: "ok" | "bad" | "warn" | "muted" } {
  if (impact === "positive") return { text: "reads positive", tone: "ok" };
  if (impact === "negative") return { text: "reads negative", tone: "bad" };
  if (impact === "mixed") return { text: "mixed", tone: "warn" };
  return { text: "no clear impact", tone: "muted" };
}

export type { Dashboard };
