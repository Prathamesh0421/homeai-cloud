/** Model Management (/ops/models): registered versions, deployment status, create a version. */

import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ModelEvaluation,
  type ModelSummary,
  c3Keys,
  createModel,
  getDeployment,
  getModel,
  listModels,
} from "../../api/c3";
import { ApiError } from "../../api/http";
import {
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  KpiTile,
  useToasts,
  type Column,
} from "../../shared";
import { labelText, percent, relativeTime, workerIsStale } from "./format";
import { useDialogFocus } from "./a11y";

const DEPLOY_POLL_MS = 10_000;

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
      {labelText(status)}
    </span>
  );
}

export default function ModelsPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const toasts = useToasts();
  const [showCreate, setShowCreate] = useState(false);

  const models = useQuery({ queryKey: c3Keys.models(), queryFn: listModels });
  const deploy = useQuery({
    queryKey: c3Keys.deployment(),
    queryFn: getDeployment,
    refetchInterval: DEPLOY_POLL_MS,
  });

  // The deployment poll names the active model by id only; the name and metrics come from its detail.
  const activeId = (deploy.data?.active_model?.id as string | undefined) ?? "";
  const active = useQuery({
    queryKey: c3Keys.model(activeId),
    queryFn: () => getModel(activeId),
    enabled: Boolean(activeId),
  });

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

  const liveWorkers = useMemo(
    () => (deploy.data?.workers ?? []).filter((w) => !workerIsStale(w.last_heartbeat)),
    [deploy.data],
  );

  return (
    <div className="space-y-5">
      <div className="flex items-baseline justify-between">
        <h1 className="text-2xl font-semibold tracking-tight text-ink">Models</h1>
        <Button onClick={() => setShowCreate(true)}>New version</Button>
      </div>

      {/* Deployment status KPIs */}
      {deploy.data && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <KpiTile
            label="Active model"
            value={
              deploy.data.active_model
                ? `${(deploy.data.active_model as Record<string, unknown>).version ?? "—"}`
                : "none"
            }
            hint={deploy.data.active_model ? (active.data?.name ?? "") : "no active model"}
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
        <section className="rounded-xl border border-border bg-surface p-4" aria-labelledby="active-performance">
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
            <p className="mt-2 text-sm text-muted">Loading metrics…</p>
          ) : active.isError ? (
            <p className="mt-2 text-sm text-danger">Could not load the active model: {active.error.message}</p>
          ) : (
            <ActiveMetrics evaluations={active.data.evaluations} />
          )}
        </section>
      )}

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

/** Accuracy, macro F1 and latency of the newest evaluation. */
function ActiveMetrics({ evaluations }: { evaluations: ModelEvaluation[] }) {
  const finished = (e: ModelEvaluation) => new Date(e.finished_at ?? e.started_at).getTime();
  const latest = [...evaluations].sort((a, b) => finished(b) - finished(a))[0]?.metrics;
  if (!latest) return <p className="mt-2 text-sm text-muted">Not evaluated</p>;
  return (
    <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
      <KpiTile label="Accuracy" value={percent(latest.accuracy, 1)} hint={latest.dataset} />
      <KpiTile label="Macro F1" value={percent(latest.macro_f1, 1)} />
      <KpiTile
        label="Latency per clip"
        value={latest.avg_latency_ms === undefined ? "—" : `${latest.avg_latency_ms} ms`}
        hint={latest.p95_latency_ms === undefined ? undefined : `p95 ${latest.p95_latency_ms} ms`}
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
