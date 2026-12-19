import type { ReactNode } from "react";
import { SEVERITY_LABEL } from "../lib/format";
import { useStore } from "../lib/store";
import type { Severity } from "../types";

/** Severity is never colour-only: each level also has its own shape and a text label. */
export function SeverityTag({ level, score }: { level: Severity; score?: number }) {
  return (
    <span className={`sev sev-${level}`}>
      <i aria-hidden="true" />
      {SEVERITY_LABEL[level]}
      {score !== undefined && <b>{Math.round(score)}</b>}
    </span>
  );
}

export function Toast() {
  const t = useStore((s) => s.toast);
  if (!t) return null;
  return (
    <div className={`toast toast-${t.tone}`} role={t.tone === "error" ? "alert" : "status"}>
      {t.text}
    </div>
  );
}

export function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="section">
      <header>
        <h3>{title}</h3>
        {aside}
      </header>
      {children}
    </section>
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
