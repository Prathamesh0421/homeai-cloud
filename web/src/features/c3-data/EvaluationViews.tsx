/** Views of one evaluation's metrics, shared by the Models and Model Detail pages. */

import type { EvaluationMetrics } from "../../api/c3";
import { labelText, percent } from "./format";

export function LatestEvaluationSummary({ metrics }: { metrics: EvaluationMetrics }) {
  const values = [
    ["Dataset", metrics.dataset],
    ["Clips", metrics.n_clips?.toLocaleString() ?? "—"],
    ["Accuracy", percent(metrics.accuracy, 1)],
    ["Macro F1", percent(metrics.macro_f1, 1)],
    ["Average latency", metrics.avg_latency_ms === undefined ? "—" : `${metrics.avg_latency_ms.toFixed(0)} ms`],
    ["P95 latency", metrics.p95_latency_ms === undefined ? "—" : `${metrics.p95_latency_ms.toFixed(0)} ms`],
  ];
  return (
    <dl className="grid grid-cols-2 gap-3 rounded-xl border border-border bg-surface p-4 shadow-card sm:grid-cols-3 lg:grid-cols-6">
      {values.map(([label, value]) => (
        <div key={label}>
          <dt className="text-xs font-medium uppercase tracking-wide text-muted">{label}</dt>
          <dd className="mt-1 text-sm font-semibold tnum text-ink">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function PerLabelTable({ metrics }: { metrics: EvaluationMetrics }) {
  const rows = Object.entries(metrics.per_label ?? {});
  if (rows.length === 0) return <p className="text-xs text-muted">No per-label metrics were returned.</p>;
  return (
    <div className="overflow-x-auto rounded-xl border border-border bg-surface shadow-card">
      <table className="w-full text-sm">
        <caption className="sr-only">Per-label metrics for the latest evaluation</caption>
        <thead className="border-b border-border bg-surface-2 text-left text-xs uppercase tracking-wide text-muted">
          <tr><th className="px-4 py-2">Label</th><th className="px-4 py-2">Precision</th><th className="px-4 py-2">Recall</th><th className="px-4 py-2">F1</th><th className="px-4 py-2">Support</th></tr>
        </thead>
        <tbody>
          {rows.map(([label, values]) => (
            <tr key={label} className="border-b border-border/50 last:border-0">
              <th scope="row" className="px-4 py-2 text-left font-medium text-ink">{labelText(label)}</th>
              <td className="px-4 py-2 tnum text-muted">{percent(values.precision, 1)}</td>
              <td className="px-4 py-2 tnum text-muted">{percent(values.recall, 1)}</td>
              <td className="px-4 py-2 tnum text-muted">{percent(values.f1, 1)}</td>
              <td className="px-4 py-2 tnum text-muted">{values.support}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ConfusionMatrix({ metrics }: { metrics: EvaluationMetrics }) {
  const labels = metrics.labels ?? [];
  const confusion = metrics.confusion ?? [];
  if (labels.length === 0 || confusion.length === 0) return <p className="text-xs text-muted">No confusion matrix was returned.</p>;
  const max = Math.max(1, ...confusion.flat());
  return (
    <div className="overflow-x-auto rounded-xl border border-border bg-surface p-4 shadow-card">
      <table className="mx-auto text-center text-xs">
        <caption className="mb-3 text-left text-sm font-semibold text-ink">Confusion matrix — rows are actual, columns are predicted</caption>
        <thead><tr><th scope="col" className="p-2 text-muted">Actual ↓ / Predicted →</th>{labels.map((label) => <th scope="col" key={label} className="p-2 font-medium text-muted">{labelText(label)}</th>)}</tr></thead>
        <tbody>
          {labels.map((label, rowIndex) => (
            <tr key={label}>
              <th scope="row" className="p-2 text-right font-medium text-muted">{labelText(label)}</th>
              {labels.map((columnLabel, columnIndex) => {
                const count = confusion[rowIndex]?.[columnIndex] ?? 0;
                const opacity = 0.08 + (count / max) * 0.45;
                return (
                  <td
                    key={columnLabel}
                    aria-label={`Actual ${labelText(label)}, predicted ${labelText(columnLabel)}: ${count}`}
                    className={`min-w-12 border border-surface p-2 tnum ${rowIndex === columnIndex ? "font-semibold text-ink ring-1 ring-inset ring-primary" : "text-ink"}`}
                    style={{ backgroundColor: `rgb(37 99 235 / ${opacity})` }}
                  >
                    {count}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
