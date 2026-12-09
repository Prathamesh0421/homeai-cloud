/** Evaluation helpers shared by the Models and Model Detail pages. */

import type { EvaluationMetrics, ModelEvaluation, ModelSummary } from "../../api/c3";
import { percent } from "./format";

export function newestFirst(evaluations: ModelEvaluation[]): ModelEvaluation[] {
  const finished = (e: ModelEvaluation) => new Date(e.finished_at ?? e.started_at).getTime();
  return [...evaluations].sort((a, b) => finished(b) - finished(a));
}

export function metricValue(metrics: Record<string, unknown> | EvaluationMetrics | null, key: string): number | null {
  const value = metrics && key in metrics ? (metrics as Record<string, unknown>)[key] : undefined;
  return typeof value === "number" ? value : null;
}

/** Clips on the confusion matrix diagonal out of all clips, or null without a matrix. */
export function correctClips(metrics: EvaluationMetrics): { correct: number; total: number } | null {
  const confusion = metrics.confusion ?? [];
  if (confusion.length === 0) return null;
  const correct = confusion.reduce((sum, row, index) => sum + (row[index] ?? 0), 0);
  const total = metrics.n_clips ?? confusion.flat().reduce((sum, count) => sum + count, 0);
  return { correct, total };
}

interface ActivationWording {
  /** How a model is referred to in the comparison. */
  describe?: (model: ModelSummary) => string;
  retiredWord?: string;
  /** The candidate has no evaluation yet and will get one before it is activated. */
  evaluateFirst?: boolean;
}

export function activationMessage(
  candidate: ModelSummary,
  active?: ModelSummary,
  { describe = (model) => model.version, retiredWord = "retired", evaluateFirst = false }: ActivationWording = {},
): string {
  const values = (model: ModelSummary) =>
    `accuracy ${percent(metricValue(model.metrics, "accuracy"), 1)}, macro F1 ${percent(metricValue(model.metrics, "macro_f1"), 1)}`;
  const question = `Activate ${candidate.name} ${candidate.version}?`;
  const current = active ? `Active ${describe(active)}: ${values(active)}.` : "There is no active model.";
  if (evaluateFirst) {
    return `${question} It is not evaluated yet, so it will be evaluated first (up to a minute), then activated. ${current}`;
  }
  const prefix = candidate.status === "retired" ? `This ${retiredWord} version will be rolled back into service. ` : "";
  return `${prefix}${question} ${current} Candidate ${describe(candidate)}: ${values(candidate)}.`;
}
