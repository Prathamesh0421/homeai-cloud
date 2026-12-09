/** Model Management (/ops/models): switch the active model, see how it performs, manage versions. */

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type EvaluationMetrics,
  type ModelSummary,
  activateModel,
  c3Keys,
  createModel,
  evaluateModel,
  getDeployment,
  getModel,
  listModels,
} from "../../api/c3";
import { ApiError } from "../../api/http";
import {
  Button,
  ConfirmDialog,
  DataTable,
  EmptyState,
  ErrorState,
  KpiTile,
  useToasts,
  type Column,
} from "../../shared";
import { labelText, percent, relativeTime, workerIsStale } from "./format";
import { useDialogFocus, useFocusRequest } from "./a11y";
import { activationMessage, correctClips, newestFirst } from "./evaluation";
import { ConfusionMatrix, PerLabelTable } from "./EvaluationViews";
import { ModelSwitcher } from "./ModelSwitcher";

const DEPLOY_POLL_MS = 10_000;
// While a switch waits for the workers to pick up the new model.
const SWITCH_POLL_MS = 3_000;
const SWITCH_TIMEOUT_MS = 60_000;

/** How the model statuses read on this page. */
const STATUS_LABEL: Record<string, string> = {
  active: "Active",
  evaluated: "Ready",
  registered: "Not evaluated",
  retired: "Previous",
};

interface Switch {
  target: ModelSummary;
  phase: "evaluating" | "activating" | "waiting" | "done" | "timeout";
  /** Live workers on the target model, taken when the switch finished or timed out. */
  workers?: { onTarget: number; total: number };
}

const STATUS_TONE: Record<string, string> = {
  active: "bg-success-soft text-success border-success/30",
  evaluated: "bg-accent-soft text-accent border-accent/30",
  registered: "border-border-strong text-muted",
  retired: "bg-surface-2 text-muted border-border",
};

function StatusBadge({ status }: { status: string }) {
  const tone = STATUS_TONE[status] ?? STATUS_TONE.registered;
  return (
    <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium ${tone}`}>
      {STATUS_LABEL[status] ?? labelText(status)}
    </span>
  );
}

export default function ModelsPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const toasts = useToasts();
  const { push } = toasts;
  const requestFocus = useFocusRequest();
  const [showCreate, setShowCreate] = useState(false);
  const [candidate, setCandidate] = useState<ModelSummary | null>(null);
  const [switching, setSwitching] = useState<Switch | null>(null);
  const switcherRef = useRef<HTMLDivElement>(null);
  const evaluateRef = useRef<HTMLSpanElement>(null);

  const waiting = switching?.phase === "waiting";
  const busy = waiting || switching?.phase === "evaluating" || switching?.phase === "activating";

  const models = useQuery({ queryKey: c3Keys.models(), queryFn: listModels });
  const deploy = useQuery({
    queryKey: c3Keys.deployment(),
    queryFn: getDeployment,
    refetchInterval: waiting ? SWITCH_POLL_MS : DEPLOY_POLL_MS,
    // Keep counting workers if the tab is hidden, or the switch would wrongly time out.
    refetchIntervalInBackground: waiting,
  });

  // The deployment poll names the active model by id only; the name and metrics come from its detail.
  const activeId =
    (deploy.data?.active_model?.id as string | undefined) ??
    models.data?.find((m) => m.status === "active")?.model_id ??
    "";
  const activeSummary = models.data?.find((m) => m.model_id === activeId);
  const active = useQuery({
    queryKey: c3Keys.model(activeId),
    queryFn: () => getModel(activeId),
    enabled: Boolean(activeId),
  });
  const latest = newestFirst(active.data?.evaluations ?? [])[0]?.metrics;

  // Someone else may have switched models: the list's statuses are then out of date.
  const seenActiveId = useRef(activeId);
  useEffect(() => {
    if (seenActiveId.current && seenActiveId.current !== activeId) {
      qc.invalidateQueries({ queryKey: c3Keys.models() });
    }
    seenActiveId.current = activeId;
  }, [activeId, qc]);

  const liveWorkers = useMemo(
    () => (deploy.data?.workers ?? []).filter((w) => !workerIsStale(w.last_heartbeat)),
    [deploy.data],
  );

  // Compared by model_id: two models can carry the same version.
  const onTarget = switching ? liveWorkers.filter((w) => w.model_id === switching.target.model_id).length : 0;
  const arrived =
    waiting && activeId === switching?.target.model_id && liveWorkers.length > 0 && onTarget === liveWorkers.length;
  const counts = useRef({ onTarget: 0, total: 0 });
  counts.current = { onTarget, total: liveWorkers.length };

  const focusSwitcher = () => switcherRef.current?.querySelector<HTMLElement>('[aria-checked="true"]');

  useEffect(() => {
    if (!arrived) return;
    setSwitching((s) => s && { ...s, phase: "done", workers: counts.current });
    push({ tone: "success", message: "Model switched" });
    requestFocus(focusSwitcher);
  }, [arrived, push, requestFocus]);

  useEffect(() => {
    if (!waiting) return;
    const timer = window.setTimeout(() => {
      setSwitching((s) => s && { ...s, phase: "timeout", workers: counts.current });
      push({ tone: "warning", message: "The model is active, but not every worker has picked it up yet." });
      requestFocus(focusSwitcher);
    }, SWITCH_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [waiting, push, requestFocus]);

  function refreshModels() {
    return Promise.all([
      qc.invalidateQueries({ queryKey: c3Keys.models() }),
      qc.invalidateQueries({ queryKey: ["c3", "model"] }),
      qc.invalidateQueries({ queryKey: c3Keys.deployment() }),
    ]);
  }

  async function switchTo(target: ModelSummary) {
    setCandidate(null);
    try {
      if (target.status === "registered") {
        setSwitching({ target, phase: "evaluating" });
        await evaluateModel(target.model_id);
      }
      setSwitching({ target, phase: "activating" });
      await activateModel(target.model_id);
    } catch (error) {
      setSwitching(null);
      push({ tone: "error", message: error instanceof ApiError ? error.message : "Could not switch models." });
      requestFocus(focusSwitcher);
      await refreshModels(); // the evaluation may have succeeded before the activation failed
      return;
    }
    setSwitching({ target, phase: "waiting" });
    await refreshModels();
  }

  const evaluate = useMutation({
    mutationFn: (modelId: string) => evaluateModel(modelId),
    onSuccess: async () => {
      await refreshModels();
      push({ tone: "success", message: "Evaluation complete" });
    },
    onError: (error) => push({ tone: "error", message: error instanceof ApiError ? error.message : "Evaluation failed." }),
    onSettled: () => requestFocus(() => evaluateRef.current?.querySelector("button")),
  });

  function evaluateButton(label: string) {
    return (
      <span ref={evaluateRef} className="inline-block">
        <Button variant="secondary" onClick={() => evaluate.mutate(activeId)} disabled={evaluate.isPending || busy}>
          {evaluate.isPending ? "Evaluating…" : label}
        </Button>
      </span>
    );
  }

  const columns: Column<ModelSummary>[] = [
    {
      key: "version",
      header: "Version",
      render: (m) => (
        <button
          type="button"
          className="font-medium text-ink hover:underline"
          onClick={() => navigate(`/ops/models/${m.model_id}`)}
        >
          {m.name} {m.version}
        </button>
      ),
      sortValue: (m) => m.version,
    },
    { key: "status", header: "Status", render: (m) => <StatusBadge status={m.status} />, sortValue: (m) => m.status },
    { key: "source", header: "Source", render: (m) => <span className="text-muted">{m.source}</span> },
    {
      key: "accuracy",
      header: "Accuracy",
      render: (m) => (
        <span className="tnum text-muted">
          {typeof m.metrics?.accuracy === "number" ? percent(m.metrics.accuracy as number, 1) : "—"}
        </span>
      ),
    },
    {
      key: "created",
      header: "Registered",
      render: (m) => (
        <time dateTime={m.created_at} title={new Date(m.created_at).toLocaleString()}>
          {relativeTime(m.created_at)}
        </time>
      ),
      sortValue: (m) => m.created_at,
    },
  ];

  return (
    <div className="space-y-5">
      <div className="flex items-baseline justify-between">
        <h1 className="text-2xl font-semibold tracking-tight text-ink">Model Management</h1>
        <Button variant="secondary" onClick={() => setShowCreate(true)}>
          New version
        </Button>
      </div>

      {models.data && models.data.length > 0 && (
        <div className="space-y-2">
          <ModelSwitcher
            models={models.data}
            activeId={activeId}
            disabled={busy}
            onPick={setCandidate}
            groupRef={switcherRef}
          />
          {/* A finished switch's banner goes once someone else changes the model. */}
          {switching && (busy || activeId === switching.target.model_id) && (
            <SwitchBanner state={switching} live={counts.current} />
          )}
        </div>
      )}

      {/* Deployment status KPIs */}
      {deploy.data && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <KpiTile
            label="Active model"
            value={deploy.data.active_model ? (activeSummary?.name ?? active.data?.name ?? "—") : "none"}
            hint={
              deploy.data.active_model
                ? `version ${(deploy.data.active_model.version as string | undefined) ?? "—"}`
                : "no active model"
            }
          />
          <KpiTile
            label="Live workers"
            value={liveWorkers.length}
            hint={deploy.data.workers.length !== liveWorkers.length ? `${deploy.data.workers.length - liveWorkers.length} stale` : "all healthy"}
          />
          <KpiTile label="Queue" value={deploy.data.queue.queued} hint={`${deploy.data.queue.processing} processing · ${deploy.data.queue.failed} failed`} />
          <KpiTile label="p95 latency" value={`${deploy.data.p95_latency_ms} ms`} hint={`${deploy.data.throughput_per_min.toFixed(1)}/min`} />
        </div>
      )}

      {activeId && (
        <section className="space-y-3 rounded-xl border border-border bg-surface p-4" aria-labelledby="active-performance">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="active-performance" className="text-lg font-semibold text-ink">
              Active model performance
            </h2>
            {active.data && (
              <Link to={`/ops/models/${activeId}`} className="text-sm font-medium text-accent hover:underline">
                {active.data.name} {active.data.version} details
              </Link>
            )}
          </div>
          {active.isPending ? (
            <p className="text-sm text-muted">Loading metrics…</p>
          ) : active.isError ? (
            <p className="text-sm text-danger">Could not load the active model: {active.error.message}</p>
          ) : !latest ? (
            <p className="text-sm text-muted">Not evaluated</p>
          ) : (
            <>
              <ActiveMetrics metrics={latest} />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm text-muted">
                  Tested on {latest.n_clips ?? "—"} clips, {latest.dataset}, evaluated{" "}
                  <time dateTime={latest.evaluated_at} title={new Date(latest.evaluated_at).toLocaleString()}>
                    {relativeTime(latest.evaluated_at)}
                  </time>
                </p>
                {evaluateButton("Re-evaluate")}
              </div>
            </>
          )}
        </section>
      )}

      {active.data && (
        <section className="space-y-3" aria-labelledby="latest-evaluation">
          <h2 id="latest-evaluation" className="text-lg font-semibold text-ink">
            Latest evaluation
          </h2>
          {latest ? (
            <>
              <PerLabelTable metrics={latest} />
              <ConfusionMatrix metrics={latest} />
            </>
          ) : (
            <div className="space-y-3 text-center">
              <EmptyState
                title="Not evaluated yet"
                description="Evaluate the active model to see per-label metrics and a confusion matrix."
              />
              {evaluateButton("Evaluate now")}
            </div>
          )}
        </section>
      )}

      <section className="space-y-3" aria-labelledby="all-versions">
        <h2 id="all-versions" className="text-lg font-semibold text-ink">
          All versions
        </h2>
      {models.isPending ? (
        <div className="py-8 text-center text-sm text-muted">Loading models…</div>
      ) : models.isError ? (
        <ErrorState
          message={
            models.error instanceof ApiError && models.error.status === 403
              ? "You don't have access to model management."
              : `Could not load models: ${models.error.message}`
          }
          onRetry={() => models.refetch()}
        />
      ) : models.data.length === 0 ? (
        <EmptyState title="No models registered" description="Register a version to get started." />
      ) : (
        <DataTable columns={columns} rows={models.data} rowKey={(m) => m.model_id} onRowClick={(m) => navigate(`/ops/models/${m.model_id}`)} />
      )}
      </section>

      <ConfirmDialog
        open={candidate !== null}
        title={candidate ? `Switch to ${candidate.name} ${candidate.version}?` : ""}
        message={
          candidate
            ? activationMessage(candidate, activeSummary, {
                describe: (m) => `${m.name} ${m.version}`,
                retiredWord: "previous",
                evaluateFirst: candidate.status === "registered",
              })
            : ""
        }
        confirmLabel={candidate?.status === "registered" ? "Evaluate and switch" : "Switch"}
        onConfirm={() => candidate && switchTo(candidate)}
        onCancel={() => setCandidate(null)}
      />

      {showCreate && (
        <CreateVersionDialog
          onClose={() => setShowCreate(false)}
          onCreated={(detail) => {
            toasts.push({ tone: "success", message: `Registered ${detail.name} ${detail.version}` });
            qc.invalidateQueries({ queryKey: c3Keys.models() });
            setShowCreate(false);
            // The detail page focuses its heading: the button that opened the dialog is gone.
            navigate(`/ops/models/${detail.model_id}`, { state: { focusHeading: true } });
          }}
        />
      )}
    </div>
  );
}

/** Progress of a model switch. */
function SwitchBanner({ state, live }: { state: Switch; live: { onTarget: number; total: number } }) {
  const name = `${state.target.name} ${state.target.version}`;
  const workers = state.workers ?? live;
  const count = `Workers running ${name}: ${workers.onTarget} of ${workers.total}`;
  const text = {
    evaluating: `Evaluating ${name} (up to a minute)…`,
    activating: `Activating ${name}…`,
    waiting: count,
    done: count,
    timeout: `Warning: after ${SWITCH_TIMEOUT_MS / 1000} s, not every worker has switched. ${count}`,
  }[state.phase];
  const tone = {
    done: "border-success/30 bg-success-soft text-success",
    timeout: "border-warning/30 bg-warning-soft text-warning",
  }[state.phase as "done" | "timeout"];
  return (
    <p role="status" className={`rounded-lg border px-3.5 py-2 text-sm ${tone ?? "border-border bg-surface text-ink"}`}>
      {text}
    </p>
  );
}

/** A small "i" that shows ``text`` on hover or keyboard focus. */
function InfoTip({ label, text }: { label: string; text: string }) {
  const id = useId();
  return (
    <span className="group absolute right-3 top-3">
      <button
        type="button"
        aria-label={label}
        aria-describedby={id}
        className="h-5 w-5 rounded-full border border-border-strong text-xs text-muted focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
      >
        i
      </button>
      <span
        id={id}
        role="tooltip"
        className="invisible absolute right-0 top-6 z-10 w-56 rounded-md border border-border bg-surface px-3 py-2 text-left text-xs text-ink shadow-pop group-focus-within:visible group-hover:visible"
      >
        {text}
      </span>
    </span>
  );
}

/** Accuracy, macro F1 and latency of the newest evaluation. */
function ActiveMetrics({ metrics }: { metrics: EvaluationMetrics }) {
  const clips = correctClips(metrics);
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
      <KpiTile
        label="Accuracy"
        value={percent(metrics.accuracy, 1)}
        hint={clips ? `${clips.correct} of ${clips.total} clips correct` : undefined}
      />
      <div className="relative [&>div:first-child]:h-full">
        <KpiTile label="Macro F1" value={percent(metrics.macro_f1, 1)} />
        <InfoTip label="About macro F1" text="Labels with no test clips count as 0." />
      </div>
      <KpiTile
        label="Latency per clip"
        value={metrics.avg_latency_ms === undefined ? "—" : `${metrics.avg_latency_ms} ms`}
        hint={metrics.p95_latency_ms === undefined ? undefined : `p95 ${metrics.p95_latency_ms} ms`}
      />
    </div>
  );
}

function CreateVersionDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (d: { model_id: string; name: string; version: string }) => void;
}) {
  const [version, setVersion] = useState("");
  const [notes, setNotes] = useState("");
  const mutation = useMutation({
    mutationFn: () => createModel({ version: version.trim(), notes: notes.trim() || undefined }),
    onSuccess: onCreated,
  });
  const { panelRef, initialRef } = useDialogFocus<HTMLFormElement, HTMLInputElement>(onClose);
  const canCreate = Boolean(version.trim()) && !mutation.isPending;
  // 409 (taken) and 422 (malformed) are about the version that was typed.
  const versionRejected =
    mutation.error instanceof ApiError && (mutation.error.status === 409 || mutation.error.status === 422);

  useEffect(() => {
    if (mutation.isError) initialRef.current?.focus();
  }, [mutation.isError, initialRef]);

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/30 p-4" role="dialog" aria-modal="true" aria-label="New model version">
      <form
        ref={panelRef}
        noValidate
        className="w-full max-w-md rounded-xl border border-border bg-surface p-5 shadow-lg"
        onSubmit={(e) => {
          e.preventDefault();
          if (canCreate) mutation.mutate();
        }}
      >
        <h2 className="text-lg font-semibold text-ink">New model version</h2>
        <p className="mt-1 text-xs text-muted">Registers a new version from the bundled base model.</p>
        <label className="mt-4 block text-sm">
          <span className="text-muted">Version</span>
          <input
            ref={initialRef}
            className="mt-1 w-full rounded-md border border-border-strong bg-surface px-3 py-2 text-ink"
            placeholder="e.g. 1.1.0"
            value={version}
            aria-invalid={versionRejected || undefined}
            aria-describedby={mutation.isError ? "create-version-error" : undefined}
            onChange={(e) => {
              setVersion(e.target.value);
              if (mutation.isError) mutation.reset();
            }}
          />
        </label>
        <label className="mt-3 block text-sm">
          <span className="text-muted">Notes (optional)</span>
          <input
            className="mt-1 w-full rounded-md border border-border-strong bg-surface px-3 py-2 text-ink"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
        </label>
        {mutation.isError && (
          <p id="create-version-error" role="alert" className="mt-2 text-sm text-danger">
            {mutation.error instanceof ApiError ? mutation.error.message : "Could not create the version."}
          </p>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={!canCreate}>
            {mutation.isPending ? "Creating…" : "Create"}
          </Button>
        </div>
      </form>
    </div>
  );
}
