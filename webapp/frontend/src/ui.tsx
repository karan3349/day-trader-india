import type { ReactNode } from "react";
import type { Lang } from "./i18n";
import { SECTION_HELP } from "./i18n";
import type { Status } from "./types";

export type Tone = "ok" | "info" | "warn" | "bad" | "muted";

const GLYPH: Record<string, string> = { LIVE: "●", DELAYED: "◐", STALE: "▲", DEMO: "◆", UNAVAILABLE: "✕", OK: "✓", PARTIAL: "◑", OFF: "–", CLOSED: "–", UNVERIFIED: "?" };
const STATUS_TONE: Record<string, Tone> = { LIVE: "ok", OK: "ok", DELAYED: "warn", PARTIAL: "warn", STALE: "bad", UNAVAILABLE: "bad", DEMO: "info", OFF: "muted", CLOSED: "muted", UNVERIFIED: "warn" };

/** A data-freshness badge: always an icon AND a word, so colour is never the only signal. */
export function Badge({ status }: { status: Status | string }) {
  const s = String(status).toUpperCase();
  return (
    <span className={"badge tone-" + (STATUS_TONE[s] ?? "muted")} title={s}>
      <span aria-hidden="true">{GLYPH[s] ?? "?"}</span> {s}
    </span>
  );
}

export function Pill({ tone, icon, children }: { tone: Tone; icon?: string; children: ReactNode }) {
  return (
    <span className={"pill tone-" + tone}>
      {icon && <span aria-hidden="true">{icon}</span>} {children}
    </span>
  );
}

export function Stat({ label, value, hint, tone = "muted", onClick }: { label: string; value: ReactNode; hint?: ReactNode; tone?: Tone; onClick?: () => void }) {
  const inner = (
    <>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {hint && <span className="stat-hint">{hint}</span>}
    </>
  );
  return onClick ? (
    <button type="button" className={"stat tone-bar-" + tone} onClick={onClick}>{inner}</button>
  ) : (
    <div className={"stat tone-bar-" + tone}>{inner}</div>
  );
}

/** A score out of `max` as filled segments plus the number, readable without colour. */
export function Meter({ value, max, label }: { value: number; max: number; label: string }) {
  return (
    <span className="meter" role="img" aria-label={label + ": " + value + " of " + max}>
      {Array.from({ length: max }, (_, i) => <i key={i} className={i < value ? "on" : ""} />)}
      <b>{value}/{max}</b>
    </span>
  );
}

export function SectionHeader({ id, title, subtitle, lang, actions }: { id: string; title: string; subtitle: string; lang: Lang; actions?: ReactNode }) {
  return (
    <header className="section-head">
      <div>
        <h2 id={"h-" + id}>{title}</h2>
        <p className="subtitle">{subtitle}</p>
        <details className="help">
          <summary>What is this section?</summary>
          <p>{SECTION_HELP[id]?.[lang] ?? ""}</p>
        </details>
      </div>
      {actions && <div className="head-actions">{actions}</div>}
    </header>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <p>{children}</p>}
    </div>
  );
}

export function Toasts({ items }: { items: { id: number; ok: boolean; text: string }[] }) {
  return (
    <div className="toasts" role="status" aria-live="polite">
      {items.map((i) => (
        <div key={i.id} className={"toast " + (i.ok ? "tone-ok" : "tone-bad")}>
          <strong>{i.ok ? "Done: " : "Failed: "}</strong>{i.text}
        </div>
      ))}
    </div>
  );
}
