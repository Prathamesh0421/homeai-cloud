/** KpiTile: single metric with label and optional delta. */

export interface KpiTileProps {
  label: string;
  value: string | number;
  hint?: string;
  delta?: { value: string; positive?: boolean };
  /** Visual tone; "warning" highlights attention (e.g. feeds offline) in brand blue. */
  tone?: "default" | "warning";
}

export function KpiTile({ label, value, hint, delta, tone = "default" }: KpiTileProps) {
  const isWarning = tone === "warning";
  return (
    <div
      className={`rounded-xl border p-4 shadow-card ${
        isWarning ? "border-accent/30 bg-accent-soft" : "border-border bg-surface"
      }`}
    >
      <div className={`text-xs font-medium uppercase tracking-wide ${isWarning ? "text-accent" : "text-muted"}`}>
        {label}
      </div>
      <div className={`mt-1 text-2xl font-semibold tnum ${isWarning ? "text-primary" : "text-ink"}`}>{value}</div>
      {hint && <div className="mt-0.5 text-xs text-muted">{hint}</div>}
      {delta && (
        <div
          className={`mt-1 text-xs font-medium ${
            delta.positive ? "text-success" : "text-danger"
          }`}
        >
          {delta.value}
        </div>
      )}
    </div>
  );
}
