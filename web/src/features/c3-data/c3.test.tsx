/** C3-15..18: api/c3.ts, format helpers, and the seven C3 UI pages. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { type ModelSummary, detectionsStats, listModels, recordsQuery } from "../../api/c3";
import ModelsPage from "./ModelsPage";
import ModelDetailPage from "./ModelDetailPage";
import ClassifyPage from "./ClassifyPage";
import RecordsPage from "./RecordsPage";
import DictionaryPage from "./DictionaryPage";
import IntegrityPage from "./IntegrityPage";
import ActivityPage from "./ActivityPage";
import {
  HOUSE,
  TENANT,
  activity,
  classifyResult,
  deployment,
  evaluationMetrics,
  integrityReport,
  model,
  modelDetail,
  modelEvaluation,
  page,
  renderPage,
  signIn,
  stubFetch,
} from "./testing";
import { BAND_LABEL, utcHourLabel, workerIsStale } from "./format";

beforeEach(() => {
  sessionStorage.clear();
  signIn();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

// --- format + client ------------------------------------------------------------------------

describe("format", () => {
  it("labels a UTC hour with the UTC suffix (no local conversion)", () => {
    expect(utcHourLabel(0)).toBe("00:00 UTC");
    expect(utcHourLabel(14)).toBe("14:00 UTC");
  });

  it("calls a worker stale past ~2 intervals", () => {
    const now = new Date("2026-06-01T12:00:00Z");
    expect(workerIsStale("2026-06-01T11:59:30Z", now)).toBe(false);
    expect(workerIsStale("2026-06-01T11:55:00Z", now)).toBe(true);
    expect(workerIsStale(null, now)).toBe(true);
  });

  it("maps insufficient_data to a 'collecting data' label", () => {
    expect(BAND_LABEL.insufficient_data).toBe("Collecting data");
  });
});

describe("api/c3", () => {
  it("builds the records query", () => {
    expect(recordsQuery({ tenantId: "t1", houseId: HOUSE, filter: "top_label:dog", page: 2 })).toBe(
      `tenant_id=t1&house_id=${HOUSE}&filter=top_label%3Adog&page=2&page_size=25`,
    );
  });

  it("unwraps a models list and stats", async () => {
    stubFetch({
      "GET /api/v1/models": { body: { data: [model(), model({ model_id: "m2", version: "1.1.0", status: "registered" })] } },
      "GET /api/v1/detections/stats": { body: { data: [{ key: "dog", count: 3 }] } },
    });
    expect((await listModels()).length).toBe(2);
    expect((await detectionsStats({ groupBy: "top_label" }))[0]).toEqual({ key: "dog", count: 3 });
  });
});

// --- Models ---------------------------------------------------------------------------------

describe("ModelsPage", () => {
  function renderModels() {
    return renderPage("/ops/models", <ModelsPage />, "/ops/models");
  }

  it("lists versions with deployment KPIs", async () => {
    stubFetch({
      "GET /api/v1/models": { body: { data: [model(), model({ model_id: "m2", version: "1.1.0", status: "registered" })] } },
      "GET /api/v1/models/deployment": { body: { data: deployment() } },
    });
    renderModels();
    expect(await screen.findByText("yamnet 1.0.0")).toBeInTheDocument();
    expect(screen.getByText("yamnet 1.1.0")).toBeInTheDocument();
    // 1 worker, fresh heartbeat -> 1 live, "all healthy" (unique hint text).
    expect(screen.getByText("all healthy")).toBeInTheDocument();
  });

  it("shows the active model's newest evaluation, linked to its detail page", async () => {
    const older = modelEvaluation({
      evaluation_id: "e-old",
      finished_at: "2026-06-01T12:00:00Z",
      metrics: evaluationMetrics({ accuracy: 0.5, macro_f1: 0.4 }),
    });
    const newest = modelEvaluation({
      metrics: evaluationMetrics({ accuracy: 0.875, macro_f1: 0.364, avg_latency_ms: 115, p95_latency_ms: 146 }),
    });
    stubFetch({
      "GET /api/v1/models": { body: { data: [model({ model_id: "m1" })] } },
      "GET /api/v1/models/deployment": { body: { data: deployment() } },
      "GET /api/v1/models/m1": {
        body: { data: modelDetail({ model_id: "m1", name: "yamnet-lite", evaluations: [older, newest] }) },
      },
    });
    renderModels();

    const card = await screen.findByRole("region", { name: "Active model performance" });
    expect(await within(card).findByText("87.5%")).toBeInTheDocument();
    expect(within(card).getByText("36.4%")).toBeInTheDocument();
    expect(within(card).getByText("115 ms")).toBeInTheDocument();
    expect(within(card).queryByText("50.0%")).not.toBeInTheDocument();
    fireEvent.click(within(card).getByRole("link", { name: "yamnet-lite 1.0.0 details" }));
    expect(await screen.findByTestId("model-detail-route")).toBeInTheDocument();
  });

  // m1 is yamnet (active); m2 is yamnet-lite, with the same version on purpose.
  const yamnet = model({ model_id: "m1", metrics: { accuracy: 1, macro_f1: 0.5 } });
  const lite = (overrides: Partial<ModelSummary> = {}) =>
    model({
      model_id: "m2",
      name: "yamnet-lite",
      status: "evaluated",
      metrics: { accuracy: 0.875, macro_f1: 0.364 },
      ...overrides,
    });

  const worker = (modelId: string, host = "host-1") => ({
    ...deployment().workers[0],
    worker_id: host,
    model_id: modelId,
    last_heartbeat: new Date().toISOString(),
  });

  /** A stack whose active model follows POST .../activate; workers report ``workerModels()``. */
  function stubSwitching(
    other: ModelSummary,
    workerModels: (activeId: string) => string[] = (id) => [id],
    activateReply?: { status: number; body: unknown },
  ) {
    let activeId = "m1";
    return stubFetch({
      "GET /api/v1/models": () => ({
        body: {
          data: [yamnet, other].map((m) =>
            m.model_id === activeId ? { ...m, status: "active" } : m.status === "active" ? { ...m, status: "retired" } : m,
          ),
        },
      }),
      "GET /api/v1/models/deployment": () => ({
        body: {
          data: deployment({
            active_model: { id: activeId, version: "1.0.0" },
            workers: workerModels(activeId).map((id, i) => worker(id, `host-${i}`)),
          }),
        },
      }),
      "GET /api/v1/models/m1": { body: { data: modelDetail({ ...yamnet, evaluations: [modelEvaluation()] }) } },
      "GET /api/v1/models/m2": { body: { data: modelDetail({ ...other, evaluations: [] }) } },
      "POST /api/v1/models/m2/evaluate": { body: { data: evaluationMetrics() } },
      "POST /api/v1/models/m2/activate": () => {
        if (activateReply) return activateReply;
        activeId = "m2";
        return { body: { data: modelDetail({ ...other, status: "active" }) } };
      },
    });
  }

  const radio = (name: RegExp) => screen.findByRole("radio", { name });
  const posts = (calls: { method: string; url: string }[]) => calls.filter((c) => c.method === "POST").map((c) => c.url);

  it("shows a switcher with the active model selected", async () => {
    stubSwitching(lite());
    renderModels();

    const group = await screen.findByRole("radiogroup", { name: "Choose the active model" });
    const [first, second] = within(group).getAllByRole("radio");
    expect(first).toHaveTextContent("yamnet 1.0.0Active");
    expect(first).toBeChecked();
    expect(second).toHaveTextContent("yamnet-lite 1.0.0Accuracy 87.5%");
    expect(second).not.toBeChecked();
  });

  it("uses friendly status labels in the versions table", async () => {
    stubFetch({
      "GET /api/v1/models": {
        body: {
          data: [
            yamnet,
            lite(),
            lite({ model_id: "m3", version: "2.0.0", status: "registered", metrics: null }),
            lite({ model_id: "m4", version: "0.9.0", status: "retired" }),
          ],
        },
      },
    });
    renderModels();

    const table = await screen.findByRole("region", { name: "All versions" });
    for (const label of ["Active", "Ready", "Not evaluated", "Previous"]) {
      expect(await within(table).findByText(label)).toBeInTheDocument();
    }
  });

  it("moves focus with the arrow keys without switching", async () => {
    stubSwitching(lite());
    renderModels();
    const active = await radio(/^yamnet 1/);
    const other = await radio(/^yamnet-lite/);
    await waitFor(() => expect(active).toBeChecked());
    expect([active.tabIndex, other.tabIndex]).toEqual([0, -1]);

    active.focus();
    fireEvent.keyDown(active, { key: "ArrowRight" });
    expect(other).toHaveFocus();
    expect([active.tabIndex, other.tabIndex]).toEqual([-1, 0]);
    fireEvent.keyDown(other, { key: "ArrowRight" }); // wraps
    expect(active).toHaveFocus();
    fireEvent.keyDown(active, { key: "ArrowLeft" });
    expect(other).toHaveFocus();

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(active).toBeChecked();
  });

  it("asks before switching, comparing both models, and does nothing on Cancel", async () => {
    const { calls } = stubSwitching(lite());
    renderModels();
    fireEvent.click(await radio(/^yamnet-lite/));

    const dialog = screen.getByRole("dialog", { name: "Switch to yamnet-lite 1.0.0?" });
    expect(dialog).toHaveTextContent("Active yamnet 1.0.0: accuracy 100.0%, macro F1 50.0%.");
    expect(dialog).toHaveTextContent("Candidate yamnet-lite 1.0.0: accuracy 87.5%, macro F1 36.4%.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(posts(calls)).toEqual([]);
  });

  it("evaluates an unevaluated model before activating it", async () => {
    const { calls } = stubSwitching(lite({ status: "registered", metrics: null }));
    renderModels();
    const other = await radio(/^yamnet-lite/);
    expect(other).toHaveTextContent("Not evaluated");
    fireEvent.click(other);

    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("evaluated first (up to a minute)");
    fireEvent.click(within(dialog).getByRole("button", { name: "Evaluate and switch" }));

    expect(await screen.findByText("Model switched")).toBeInTheDocument();
    expect(posts(calls)).toEqual(["/api/v1/models/m2/evaluate", "/api/v1/models/m2/activate"]);
    expect(await radio(/^yamnet-lite/)).toBeChecked();
  });

  it("counts workers by model_id and warns when they do not all switch in 60 s", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      // Both versions are 1.0.0: only the model_id says the second worker is still on the old one.
      stubSwitching(lite(), (activeId) => [activeId, "m1"]);
      renderModels();
      fireEvent.click(await radio(/^yamnet-lite/));
      fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Switch" }));

      expect(await screen.findByText("Workers running yamnet-lite 1.0.0: 1 of 2")).toBeInTheDocument();
      expect(await radio(/^yamnet-lite/)).toBeDisabled();

      await vi.advanceTimersByTimeAsync(60_000);
      expect(await screen.findByText(/^Warning: after 60 s.*yamnet-lite 1.0.0: 1 of 2/)).toBeInTheDocument();
      expect(screen.queryByText("Model switched")).not.toBeInTheDocument();
      expect(await radio(/^yamnet-lite/)).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("reports success once every worker is on the new model", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let caughtUp = false;
      stubSwitching(lite(), (activeId) => [caughtUp ? activeId : "m1"]);
      renderModels();
      fireEvent.click(await radio(/^yamnet-lite/));
      fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Switch" }));
      expect(await screen.findByText("Workers running yamnet-lite 1.0.0: 0 of 1")).toBeInTheDocument();

      caughtUp = true;
      await vi.advanceTimersByTimeAsync(3_000); // the faster poll while switching
      expect(await screen.findByText("Workers running yamnet-lite 1.0.0: 1 of 1")).toBeInTheDocument();
      expect(screen.getByText("Model switched")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the previous model selected and shows the API error when activation fails", async () => {
    stubSwitching(lite(), undefined, {
      status: 422,
      body: { error: { code: "validation_error", message: "model must be evaluated before activation" } },
    });
    renderModels();
    fireEvent.click(await radio(/^yamnet-lite/));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Switch" }));

    expect(await screen.findByText("model must be evaluated before activation")).toBeInTheDocument();
    expect(await radio(/^yamnet 1/)).toBeChecked();
    expect(await radio(/^yamnet-lite/)).toBeEnabled();
    expect(screen.queryByText(/Workers running/)).not.toBeInTheDocument();
  });

  it("shows clips correct, the per-label table and the confusion matrix for the active model", async () => {
    const metrics = evaluationMetrics(); // diagonal 10 + 4 of 16 clips
    stubFetch({
      "GET /api/v1/models": { body: { data: [yamnet] } },
      "GET /api/v1/models/deployment": { body: { data: deployment() } },
      "GET /api/v1/models/m1": {
        body: { data: modelDetail({ ...yamnet, evaluations: [modelEvaluation({ metrics })] }) },
      },
    });
    renderModels();

    expect(await screen.findByText("14 of 16 clips correct")).toBeInTheDocument();
    expect(screen.getByText(/Tested on 16 clips, eval-v1, evaluated/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "About macro F1" })).toHaveAccessibleDescription(
      "Labels with no test clips count as 0.",
    );
    expect(screen.getByRole("table", { name: /Per-label metrics/i })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: /Confusion matrix/i })).toBeInTheDocument();
    expect(screen.getByLabelText("Actual Glass break, predicted Dog bark: 2")).toBeInTheDocument();
  });

  it("offers Evaluate now when the active model has never been evaluated", async () => {
    let evaluated = false;
    const { calls } = stubFetch({
      "GET /api/v1/models": { body: { data: [model({ model_id: "m1", metrics: null })] } },
      "GET /api/v1/models/deployment": { body: { data: deployment() } },
      "GET /api/v1/models/m1": () => ({
        body: { data: modelDetail({ model_id: "m1", evaluations: evaluated ? [modelEvaluation()] : [] }) },
      }),
      "POST /api/v1/models/m1/evaluate": () => {
        evaluated = true;
        return { body: { data: evaluationMetrics() } };
      },
    });
    renderModels();

    const section = await screen.findByRole("region", { name: "Latest evaluation" });
    expect(within(section).getByText("Not evaluated yet")).toBeInTheDocument();
    expect(within(section).queryByRole("table")).not.toBeInTheDocument();
    fireEvent.click(within(section).getByRole("button", { name: "Evaluate now" }));

    expect(await screen.findByRole("table", { name: /Confusion matrix/i })).toBeInTheDocument();
    expect(posts(calls)).toEqual(["/api/v1/models/m1/evaluate"]);
    await waitFor(() => expect(screen.getByRole("button", { name: "Re-evaluate" })).toHaveFocus());
  });

  it("opens a version detail on click", async () => {
    stubFetch({
      "GET /api/v1/models": { body: { data: [model()] } },
      "GET /api/v1/models/deployment": { body: { data: deployment() } },
    });
    renderModels();
    fireEvent.click(await screen.findByText("yamnet 1.0.0"));
    expect(await screen.findByTestId("model-detail-route")).toBeInTheDocument();
  });

  it("creates a new version", async () => {
    const { calls } = stubFetch({
      "GET /api/v1/models": { body: { data: [model()] } },
      "GET /api/v1/models/deployment": { body: { data: deployment() } },
      "POST /api/v1/models": { body: { data: modelDetail({ model_id: "m9", version: "2.0.0", status: "registered" }) } },
    });
    renderModels();
    fireEvent.click(await screen.findByRole("button", { name: "New version" }));
    fireEvent.change(screen.getByPlaceholderText("e.g. 1.1.0"), { target: { value: "2.0.0" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")).toBeTruthy());
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ version: "2.0.0" });
  });
});

// --- Model Detail ---------------------------------------------------------------------------

describe("ModelDetailPage", () => {
  function renderDetail() {
    return renderPage("/ops/models/m1", <ModelDetailPage />, "/ops/models/:modelId");
  }

  it("renders the active model's label map read-only", async () => {
    stubFetch({
      "GET /api/v1/models/m1": { body: { data: modelDetail({ model_id: "m1", status: "active" }) } },
      "GET /api/v1/models": { body: { data: [model({ model_id: "m1" })] } },
    });
    renderDetail();
    expect(await screen.findByText("Glass break")).toBeInTheDocument(); // home label row
    expect(screen.getByText("Glass")).toBeInTheDocument();
    expect(screen.getByText("Shatter")).toBeInTheDocument();
    expect(screen.getByText(/active model's label map is read-only/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Glass break minimum confidence value")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save label map" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Active" })).toBeDisabled();
  });

  it("saves the complete label map, preserves metadata, then refetches with a re-evaluate hint", async () => {
    let detailGets = 0;
    const { calls } = stubFetch({
      "GET /api/v1/models/m1": () => {
        detailGets += 1;
        return { body: { data: modelDetail({ model_id: "m1", status: "evaluated" }) } };
      },
      "GET /api/v1/models": { body: { data: [model({ model_id: "m1", status: "evaluated" })] } },
      "GET /api/v1/models/classes": { body: { data: { classes: ["Glass", "Shatter", "Breaking glass"] } } },
      "PUT /api/v1/models/m1/label-map": { body: { data: modelDetail({ model_id: "m1", status: "evaluated" }) } },
    });
    renderDetail();
    fireEvent.change(await screen.findByLabelText("Glass break minimum confidence value"), { target: { value: "0.65" } });
    fireEvent.click(screen.getByRole("button", { name: "Save label map" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Save label-map changes?");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.some((call) => call.method === "PUT")).toBe(true));
    expect(calls.find((call) => call.method === "PUT")?.body).toEqual({
      version: "1.0.0",
      entries: [{
        home_label: "glass_break",
        category: "security",
        source_classes: ["Glass", "Shatter"],
        min_confidence: 0.65,
        rule: "max",
      }],
    });
    await waitFor(() => expect(detailGets).toBeGreaterThanOrEqual(2));
    expect(await screen.findByText(/Re-evaluate this model/i)).toBeInTheDocument();
  });

  it.each([
    [409, "model_active", "The active model cannot be changed", undefined],
    [422, "invalid_label_map", "Invalid label map", [{ msg: "Unknown source class Nonexistent" }]],
  ])("shows %i label-map errors inline and in a toast", async (status, code, message, details) => {
    stubFetch({
      "GET /api/v1/models/m1": { body: { data: modelDetail({ model_id: "m1", status: "registered" }) } },
      "GET /api/v1/models": { body: { data: [model({ model_id: "m1", status: "registered" })] } },
      "GET /api/v1/models/classes": { body: { data: { classes: [] } } },
      "PUT /api/v1/models/m1/label-map": { status, body: { error: { code, message, details } } },
    });
    renderDetail();
    fireEvent.change(await screen.findByLabelText("Glass break minimum confidence value"), { target: { value: "0.7" } });
    fireEvent.click(screen.getByRole("button", { name: "Save label map" }));
    const expected = status === 422 ? "Unknown source class Nonexistent" : message;
    expect((await screen.findAllByText(expected)).length).toBeGreaterThanOrEqual(2);
  });

  it("uses the newest evaluation for metrics, renders its confusion matrix, and orders history newest first", async () => {
    const older = modelEvaluation({
      evaluation_id: "older",
      dataset: "eval-old",
      metrics: evaluationMetrics({ accuracy: 0.51, macro_f1: 0.5 }),
      finished_at: "2026-06-01T12:00:00Z",
    });
    const latest = modelEvaluation({
      evaluation_id: "latest",
      dataset: "eval-latest",
      metrics: evaluationMetrics({ accuracy: 0.95, macro_f1: 0.92 }),
      finished_at: "2026-06-03T12:00:00Z",
    });
    stubFetch({
      "GET /api/v1/models/m1": { body: { data: modelDetail({ model_id: "m1", evaluations: [older, latest] }) } },
      "GET /api/v1/models": { body: { data: [model({ model_id: "m1" })] } },
    });
    renderDetail();
    expect((await screen.findAllByText("95.0%")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("92.0%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("table", { name: /Per-label metrics/i })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: /Confusion matrix/i })).toBeInTheDocument();
    expect(screen.getByLabelText("Actual Glass break, predicted Dog bark: 2")).toBeInTheDocument();
    const history = screen.getByRole("heading", { name: "Evaluation history" }).parentElement!;
    const rows = within(history).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("eval-latest");
    expect(rows[2]).toHaveTextContent("eval-old");
  });

  it("shows the metrics empty state when the model has no evaluations", async () => {
    stubFetch({
      "GET /api/v1/models/m1": { body: { data: modelDetail({ model_id: "m1", evaluations: [] }) } },
      "GET /api/v1/models": { body: { data: [model({ model_id: "m1" })] } },
    });
    renderDetail();
    expect(await screen.findByText("Not evaluated yet. Click Evaluate.")).toBeInTheDocument();
  });

  it("compares candidate and active metrics before activation", async () => {
    const candidate = model({ model_id: "m1", version: "1.1.0", status: "evaluated", metrics: { accuracy: 0.93, macro_f1: 0.9 } });
    const active = model({ model_id: "active", version: "1.0.0", status: "active", metrics: { accuracy: 0.91, macro_f1: 0.88 } });
    const { calls } = stubFetch({
      "GET /api/v1/models/m1": { body: { data: modelDetail(candidate) } },
      "GET /api/v1/models": { body: { data: [candidate, active] } },
      "GET /api/v1/models/classes": { body: { data: { classes: [] } } },
      "POST /api/v1/models/m1/activate": { body: { data: modelDetail({ ...candidate, status: "active" }) } },
    });
    renderDetail();
    fireEvent.click(await screen.findByRole("button", { name: "Activate" }));
    expect(screen.getByText(/Active 1.0.0: accuracy 91.0%, macro F1 88.0%.*Candidate 1.1.0: accuracy 93.0%, macro F1 90.0%/)).toBeInTheDocument();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Activate" }));
    await waitFor(() => expect(calls.find((call) => call.url.endsWith("/activate"))).toBeTruthy());
    expect(await screen.findByText("Model activated")).toBeInTheDocument();
  });

  it("labels activation of a retired model as a rollback", async () => {
    stubFetch({
      "GET /api/v1/models/m1": { body: { data: modelDetail({ model_id: "m1", status: "retired" }) } },
      "GET /api/v1/models": { body: { data: [model({ model_id: "active" })] } },
      "GET /api/v1/models/classes": { body: { data: { classes: [] } } },
    });
    renderDetail();
    fireEvent.click(await screen.findByRole("button", { name: "Roll back to this version" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("retired version will be rolled back");
  });
});

// --- Test Classify --------------------------------------------------------------------------

describe("ClassifyPage", () => {
  function renderClassify() {
    return renderPage("/ops/classify", <ClassifyPage />, "/ops/classify");
  }

  it("uploads a clip and shows labels + raw scores + latency", async () => {
    stubFetch({ "POST /api/v1/inference/test": { body: { data: classifyResult() } } });
    renderClassify();
    const file = new File([new Uint8Array([1, 2, 3])], "clip.wav", { type: "audio/wav" });
    fireEvent.change(screen.getByLabelText("Clip file"), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Classify" }));
    // "Glass break" shows both as the top-label metric and as a home-label bar; "82%" likewise.
    expect((await screen.findAllByText("Glass break")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("82%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("140 ms")).toBeInTheDocument(); // latency metric (unique)
    expect(screen.getByText("Glass")).toBeInTheDocument(); // raw YAMNet class
  });
});

// --- Records --------------------------------------------------------------------------------

describe("RecordsPage", () => {
  function renderRecords(path = "/ops/records") {
    return renderPage(path, <RecordsPage />, "/ops/records");
  }

  it("shows a scope note and lists detections, switching entity", async () => {
    const { calls } = stubFetch({
      "GET /api/v1/records/detections": {
        body: page([{ id: "d1", top_label: "dog", top_confidence: 0.6, house_id: HOUSE, detected_at: "2026-06-01T10:00:00Z" }]),
      },
      "GET /api/v1/records/houses": { body: page([{ house_id: "h1", name: "Maple", tenant_id: "t1" }]) },
    });
    renderRecords();
    expect(await screen.findByText("dog")).toBeInTheDocument();
    expect(screen.getByText(/Cloud staff: all tenants/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "houses" }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("/records/houses"))).toBe(true));
    expect(await screen.findByText("Maple")).toBeInTheDocument();
  });

  it("opens the row drawer with the full JSON", async () => {
    stubFetch({
      "GET /api/v1/records/detections": { body: page([{ id: "d1", top_label: "dog", top_confidence: 0.6, house_id: HOUSE }]) },
    });
    renderRecords();
    fireEvent.click(await screen.findByText("dog"));
    const drawer = await screen.findByRole("dialog", { name: "Record detail" });
    expect(within(drawer).getByText(/"top_label": "dog"/)).toBeInTheDocument();
  });

  it("surfaces a 429 rate-limit message", async () => {
    stubFetch({
      "GET /api/v1/records/detections": { status: 429, body: { error: { code: "rate_limited", message: "slow down" } } },
    });
    renderRecords();
    expect(await screen.findByText(/Too many requests/)).toBeInTheDocument();
  });
});

// --- Data Dictionary ------------------------------------------------------------------------

describe("DictionaryPage", () => {
  const GROUPED = {
    data: {
      version: "v1",
      generated_at: "2026-06-01T00:00:00Z",
      components: [
        {
          component: "c3",
          entities: [
            {
              name: "activity_patterns",
              store: "mongo",
              schema_name: null,
              owner_component: "c3",
              fields: [
                { name: "hours", type: "array<int>[24]", nullable: null, internal: false, description: "per-hour counts" },
                { name: "counted", type: "array", nullable: null, internal: true, description: "internal ledger" },
              ],
            },
          ],
        },
      ],
    },
  };

  function renderDict() {
    return renderPage("/ops/dictionary", <DictionaryPage />, "/ops/dictionary");
  }

  it("shows entities grouped by component and marks internal fields", async () => {
    stubFetch({
      "GET /api/v1/data-dictionary": { body: GROUPED },
      "GET /api/v1/data-dictionary/versions": { body: { data: [{ version: "v1", published_by: "u", published_at: "2026-06-01T00:00:00Z" }] } },
    });
    renderDict();
    expect(await screen.findByText("activity_patterns")).toBeInTheDocument();
    const countedRow = screen.getByText("counted").closest("tr")!;
    expect(within(countedRow).getByText("internal")).toBeInTheDocument();
  });

  it("generates a new version", async () => {
    const { calls } = stubFetch({
      "GET /api/v1/data-dictionary": { body: GROUPED },
      "GET /api/v1/data-dictionary/versions": { body: { data: [] } },
      "POST /api/v1/data-dictionary": { body: { data: { version: "v2", entities: 12 } } },
    });
    renderDict();
    await screen.findByText("activity_patterns");
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")).toBeTruthy());
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ generate: true });
  });

  it("shows the empty state when no dictionary exists (404)", async () => {
    stubFetch({
      "GET /api/v1/data-dictionary": { status: 404, body: { error: { code: "not_found", message: "none" } } },
      "GET /api/v1/data-dictionary/versions": { body: { data: [] } },
    });
    renderDict();
    expect(await screen.findByText("No dictionary yet")).toBeInTheDocument();
  });
});

// --- Integrity ------------------------------------------------------------------------------

describe("IntegrityPage", () => {
  function renderIntegrity() {
    return renderPage("/ops/integrity", <IntegrityPage />, "/ops/integrity");
  }

  it("runs a check, polls to done, and shows findings with severity", async () => {
    let status: "running" | "done" = "running";
    stubFetch({
      "GET /api/v1/integrity-reports": { body: { data: [] } },
      "POST /api/v1/integrity-checks": { body: { data: { report_id: "r1", status: "running" } } },
      "GET /api/v1/integrity-reports/r1": () => ({
        body: { data: integrityReport({ report_id: "r1", status, findings: status === "done" ? integrityReport().findings : [] }) },
      }),
    });
    const { client } = renderIntegrity();
    fireEvent.click(await screen.findByRole("button", { name: "Run check" }));
    expect(await screen.findByText("Check running…")).toBeInTheDocument();
    // Flip the server to done and force the poll (avoid waiting on the real 5s interval).
    status = "done";
    await client.invalidateQueries({ queryKey: ["c3", "integrity-report"] });
    await waitFor(() => expect(screen.getByText("Check complete")).toBeInTheDocument());
    expect(screen.getByText("Analyzed no detection")).toBeInTheDocument();
    expect(screen.getByText("High")).toBeInTheDocument();
  });

  it("surfaces 409 check_running", async () => {
    stubFetch({
      "GET /api/v1/integrity-reports": { body: { data: [] } },
      "POST /api/v1/integrity-checks": { status: 409, body: { error: { code: "check_running", message: "running" } } },
    });
    renderIntegrity();
    fireEvent.click(await screen.findByRole("button", { name: "Run check" }));
    expect(await screen.findByText(/already running/)).toBeInTheDocument();
  });
});

// --- Activity -------------------------------------------------------------------------------

describe("ActivityPage", () => {
  function renderActivity() {
    return renderPage("/ops/activity", <ActivityPage />, "/ops/activity");
  }

  // Houses + rooms selects replace the old UUID text inputs.
  function houseList() {
    return {
      data: [{ house_id: HOUSE, tenant_id: TENANT, name: "Maple St", address: null, timezone: "America/Los_Angeles", owner_user_id: null, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" }],
      meta: { page: 1, page_size: 100, total: 1 },
    };
  }

  async function pickHouse() {
    // Radix Select: open the trigger, then click the option.
    fireEvent.pointerDown(screen.getByRole("combobox", { name: "House" }), { button: 0 });
    fireEvent.click(screen.getByRole("combobox", { name: "House" }));
    const option = await screen.findByRole("option", { name: "Maple St" });
    fireEvent.click(option);
  }

  it("renders the 24-hour chart with a UTC axis after loading a house", async () => {
    stubFetch({
      "GET /api/v1/houses": { body: houseList() },
      "GET /api/v1/activity-patterns": { body: { data: [activity()] } },
    });
    renderActivity();
    await pickHouse();
    fireEvent.click(screen.getByRole("button", { name: "Load" }));
    expect(await screen.findByText("Detections per hour (UTC)")).toBeInTheDocument();
    expect(screen.getByText("00 UTC")).toBeInTheDocument();
    expect(screen.getByLabelText("14:00 UTC: 3 detections")).toBeInTheDocument();
    expect(screen.getByText("Normal")).toBeInTheDocument();
  });

  it("shows the collecting-data state when the baseline is not ready", async () => {
    stubFetch({
      "GET /api/v1/houses": { body: houseList() },
      "GET /api/v1/activity-patterns": {
        body: { data: [activity({ band: "insufficient_data", baseline_mean: null, baseline_std: null, anomaly_score: null })] },
      },
    });
    renderActivity();
    await pickHouse();
    fireEvent.click(screen.getByRole("button", { name: "Load" }));
    expect(await screen.findByText("Collecting data")).toBeInTheDocument();
    expect(screen.getByText(/needs at least 14 active days/)).toBeInTheDocument();
  });
});

// --- Keyboard accessibility (B3) -------------------------------------------------------------
//
// jsdom keeps focus on a button that becomes disabled; browsers move it to <body>. ``press``
// reproduces the browser: focus the button, activate it, then drop focus.

function press(element: HTMLElement) {
  element.focus();
  fireEvent.click(element);
  element.blur();
}

/** A reply the test releases by hand, to act while a request is still running. */
function held(body: unknown) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => (release = resolve));
  const fetchMock = vi.mocked(fetch);
  const inner = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url, init) => {
    if ((init?.method ?? "GET") !== "POST") return inner(url, init);
    await gate;
    return new Response(JSON.stringify(body), { status: 200 });
  });
  return release;
}

const UUID_1 = "aaaaaaaa-0000-4000-8000-000000000001";
const UUID_2 = "bbbbbbbb-0000-4000-8000-000000000002";

describe("Records keyboard access", () => {
  function renderRecords() {
    stubFetch({
      "GET /api/v1/records/detections": {
        body: page([
          { id: UUID_1, top_label: "dog", top_confidence: 0.6, house_id: HOUSE },
          { id: UUID_2, top_label: "cough", top_confidence: 0.7, house_id: HOUSE },
        ]),
      },
    });
    return renderPage("/ops/records", <RecordsPage />, "/ops/records");
  }

  it("opens a record from a button in its row", async () => {
    renderRecords();
    const open = await screen.findByRole("button", { name: `View record ${UUID_2}` });
    open.focus();
    fireEvent.click(open);
    expect(within(screen.getByRole("dialog", { name: "Record detail" })).getByText(/"top_label": "cough"/)).toBeInTheDocument();
  });

  it("moves focus into the detail panel, keeps it there, and returns it on Escape", async () => {
    renderRecords();
    const open = await screen.findByRole("button", { name: `View record ${UUID_1}` });
    open.focus();
    fireEvent.click(open);
    const drawer = screen.getByRole("dialog", { name: "Record detail" });
    const close = within(drawer).getByRole("button", { name: "Close" });
    expect(drawer).toHaveAttribute("aria-modal", "true");
    expect(close).toHaveFocus();
    // The only control: Tab and Shift+Tab are cancelled, so focus cannot leave the panel.
    expect(fireEvent.keyDown(close, { key: "Tab" })).toBe(false);
    expect(fireEvent.keyDown(close, { key: "Tab", shiftKey: true })).toBe(false);
    expect(close).toHaveFocus();
    fireEvent.keyDown(close, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(open).toHaveFocus();
  });

  it("makes Copy ID reachable, named by its value, and announces the copy", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderRecords();
    const copy = await screen.findByRole("button", { name: `Copy ID ${UUID_2}` });
    expect(copy).not.toHaveAttribute("tabindex");
    expect(screen.getByRole("button", { name: `Copy ID ${UUID_1}` })).toBeInTheDocument();
    fireEvent.click(copy);
    expect(writeText).toHaveBeenCalledWith(UUID_2);
    expect((await screen.findByText(`Copied ID ${UUID_2}`)).closest('[role="status"]')).not.toBeNull();
  });

  it("keeps focus on the filter when Clear disappears", async () => {
    renderRecords();
    const filter = await screen.findByRole("textbox", { name: "Filter" });
    fireEvent.change(filter, { target: { value: "top_label:dog" } });
    press(screen.getByRole("button", { name: "Clear" }));
    expect(screen.queryByRole("button", { name: "Clear" })).not.toBeInTheDocument();
    expect(filter).toHaveFocus();
  });

  it("exposes the selected entity", async () => {
    renderRecords();
    expect(screen.getByRole("button", { name: "detections" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "houses" })).toHaveAttribute("aria-pressed", "false");
  });
});

describe("Create version dialog keyboard access", () => {
  function renderModels(post: { status?: number; body: unknown }) {
    const stub = stubFetch({
      "GET /api/v1/models": { body: { data: [model()] } },
      "GET /api/v1/models/deployment": { body: { data: deployment() } },
      "GET /api/v1/models/m9": { body: { data: modelDetail({ model_id: "m9", version: "2.0.0", status: "registered" }) } },
      "GET /api/v1/models/classes": { body: { data: { classes: [] } } },
      "POST /api/v1/models": post,
    });
    renderPage("/ops/models", <ModelsPage />, "/ops/models", <ModelDetailPage />);
    return stub;
  }

  async function openDialog() {
    const opener = await screen.findByRole("button", { name: "New version" });
    opener.focus();
    fireEvent.click(opener);
    const dialog = screen.getByRole("dialog", { name: "New model version" });
    return { opener, dialog, version: within(dialog).getByLabelText("Version") };
  }

  it("moves focus in, traps Tab, closes on Escape and Cancel, and returns focus", async () => {
    renderModels({ body: {} });
    const { opener, dialog, version } = await openDialog();
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(version).toHaveFocus();
    // Create is disabled while the field is empty, so Cancel is last.
    fireEvent.keyDown(version, { key: "Tab", shiftKey: true });
    const cancel = within(dialog).getByRole("button", { name: "Cancel" });
    expect(cancel).toHaveFocus();
    fireEvent.keyDown(cancel, { key: "Tab" });
    expect(version).toHaveFocus();
    fireEvent.keyDown(version, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();

    const again = await openDialog();
    press(within(again.dialog).getByRole("button", { name: "Cancel" }));
    expect(opener).toHaveFocus();
  });

  it("submits with Enter and announces, marks and focuses a rejected version", async () => {
    const { calls } = renderModels({ status: 409, body: { error: { code: "version_exists", message: "version already exists" } } });
    const { dialog, version } = await openDialog();
    // Enter in a field submits its form when the form has an enabled submit button.
    fireEvent.change(version, { target: { value: "1.0.0" } });
    expect(within(dialog).getByRole("button", { name: "Create" })).toHaveAttribute("type", "submit");
    version.blur();
    fireEvent.submit(version.closest("form")!);
    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("version already exists");
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
    expect(version).toHaveAttribute("aria-invalid", "true");
    expect(version).toHaveAccessibleDescription("version already exists");
    expect(version).toHaveFocus();
    fireEvent.change(version, { target: { value: "1.0.1" } });
    await waitFor(() => expect(version).not.toHaveAttribute("aria-invalid"));
  });

  it("focuses the new version's heading after creating it", async () => {
    renderModels({ body: { data: modelDetail({ model_id: "m9", version: "2.0.0", status: "registered" }) } });
    const { dialog, version } = await openDialog();
    fireEvent.change(version, { target: { value: "2.0.0" } });
    press(within(dialog).getByRole("button", { name: "Create" }));
    const heading = await screen.findByRole("heading", { level: 1, name: "yamnet 2.0.0" });
    await waitFor(() => expect(heading).toHaveFocus());
  });
});

describe("Model detail focus after actions", () => {
  type Status = "registered" | "evaluated" | "retired" | "active";

  function renderDetail(status: Status, routes: Parameters<typeof stubFetch>[0] = {}) {
    let current: Status = status;
    stubFetch({
      "GET /api/v1/models/m1": () => ({ body: { data: modelDetail({ model_id: "m1", status: current }) } }),
      "GET /api/v1/models": { body: { data: [model({ model_id: "m1", status })] } },
      "GET /api/v1/models/classes": { body: { data: { classes: ["Glass", "Shatter", "Breaking glass"] } } },
      "POST /api/v1/models/m1/activate": () => {
        current = "active";
        return { body: { data: modelDetail({ model_id: "m1", status: "active" }) } };
      },
      "POST /api/v1/models/m1/evaluate": { body: { data: modelEvaluation() } },
      "PUT /api/v1/models/m1/label-map": { body: { data: modelDetail({ model_id: "m1", status: "registered" }) } },
      ...routes,
    });
    renderPage("/ops/models/m1", <ModelDetailPage />, "/ops/models/:modelId");
  }
  const heading = () => screen.getByRole("heading", { level: 1 });
  const mapHeading = () => screen.getByRole("heading", { name: "Label map" });
  const search = () => screen.getByPlaceholderText("Search model classes");
  const remove = (name: string) => screen.getByRole("button", { name: `Remove ${name} from Glass break` });
  const changeThreshold = () =>
    fireEvent.change(screen.getByLabelText("Glass break minimum confidence value"), { target: { value: "0.7" } });

  it.each([
    ["evaluated", "Activate"],
    ["retired", "Roll back to this version"],
  ] as const)("focuses the heading after activating a %s version", async (status, name) => {
    renderDetail(status);
    const opener = await screen.findByRole("button", { name });
    opener.focus();
    fireEvent.click(opener);
    press(within(screen.getByRole("dialog")).getByRole("button", { name }));
    await screen.findByText("Model activated");
    await waitFor(() => expect(heading()).toHaveFocus());
  });

  it("returns focus to Evaluate when the evaluation finishes", async () => {
    renderDetail("registered");
    const evaluate = await screen.findByRole("button", { name: "Evaluate" });
    press(evaluate);
    await screen.findByText("Evaluation complete");
    await waitFor(() => expect(evaluate).toHaveFocus());
  });

  it("leaves focus alone if the user moved on while an evaluation was running", async () => {
    renderDetail("registered");
    const evaluate = await screen.findByRole("button", { name: "Evaluate" });
    const release = held({ data: modelEvaluation() });
    press(evaluate);
    const elsewhere = screen.getByLabelText("Glass break minimum confidence value");
    elsewhere.focus();
    release();
    await screen.findByText("Evaluation complete");
    await waitFor(() => expect(evaluate).toBeEnabled());
    expect(elsewhere).toHaveFocus();
  });

  it("focuses the label map heading after a save", async () => {
    renderDetail("registered");
    await screen.findByRole("button", { name: "Save label map" });
    changeThreshold();
    press(screen.getByRole("button", { name: "Save label map" }));
    await screen.findByText(/Re-evaluate this model/);
    await waitFor(() => expect(mapHeading()).toHaveFocus());
  });

  it("focuses the label map heading after a save that was confirmed in the dialog", async () => {
    renderDetail("evaluated");
    await screen.findByRole("button", { name: "Save label map" });
    changeThreshold();
    const save = screen.getByRole("button", { name: "Save label map" });
    save.focus();
    fireEvent.click(save);
    press(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByText(/Re-evaluate this model/);
    await waitFor(() => expect(mapHeading()).toHaveFocus());
  });

  it("focuses the error when the server rejects a save", async () => {
    renderDetail("registered", {
      "PUT /api/v1/models/m1/label-map": { status: 422, body: { error: { code: "invalid_label_map", message: "Invalid label map" } } },
    });
    await screen.findByRole("button", { name: "Save label map" });
    changeThreshold();
    press(screen.getByRole("button", { name: "Save label map" }));
    const alert = await screen.findByRole("alert");
    await waitFor(() => expect(alert).toHaveFocus());
  });

  it("focuses the label map heading after Reset", async () => {
    renderDetail("registered");
    await screen.findByRole("button", { name: "Save label map" });
    changeThreshold();
    const reset = screen.getByRole("button", { name: "Reset" });
    reset.focus();
    fireEvent.click(reset);
    await waitFor(() => expect(mapHeading()).toHaveFocus());
  });

  it("moves to the next class, then the search box, as classes are removed", async () => {
    renderDetail("registered");
    await screen.findByRole("button", { name: "Save label map" });
    press(remove("Glass"));
    await waitFor(() => expect(remove("Shatter")).toHaveFocus());
    press(remove("Shatter"));
    await waitFor(() => expect(search()).toHaveFocus());
  });

  it("returns to the search box after adding a suggested class", async () => {
    renderDetail("registered");
    await screen.findByRole("button", { name: "Save label map" });
    await waitFor(() => {
      fireEvent.change(search(), { target: { value: "Break" } });
      expect(screen.getByRole("button", { name: "Breaking glass" })).toBeInTheDocument();
    });
    press(screen.getByRole("button", { name: "Breaking glass" }));
    await waitFor(() => expect(search()).toHaveFocus());
  });

  it("marks, describes and focuses a label that has no source class", async () => {
    renderDetail("registered");
    await screen.findByRole("button", { name: "Save label map" });
    press(remove("Glass"));
    press(remove("Shatter"));
    expect(search()).not.toHaveAttribute("aria-invalid");
    press(screen.getByRole("button", { name: "Save label map" }));
    await waitFor(() => expect(search()).toHaveFocus());
    expect(search()).toHaveAttribute("aria-invalid", "true");
    expect(search()).toHaveAccessibleDescription("Choose at least one source class.");
  });
});

describe("Classify, Dictionary and Integrity keyboard access", () => {
  const inStatus = (text: string | RegExp) => screen.getByText(text).closest('[role="status"]');

  function chooseClip() {
    const file = new File([new Uint8Array([1])], "clip.wav", { type: "audio/wav" });
    fireEvent.change(screen.getByLabelText("Clip file"), { target: { files: [file] } });
    return screen.getByRole("button", { name: "Classify" });
  }

  it("announces a classification result and keeps focus on Classify", async () => {
    stubFetch({ "POST /api/v1/inference/test": { body: { data: classifyResult() } } });
    renderPage("/ops/classify", <ClassifyPage />, "/ops/classify");
    const classify = chooseClip();
    press(classify);
    await screen.findByText("Home labels");
    expect(inStatus("Classification finished. Top label Glass break, confidence 82%.")).not.toBeNull();
    await waitFor(() => expect(classify).toHaveFocus());
  });

  it("announces a classification error and keeps focus on Classify", async () => {
    stubFetch({ "POST /api/v1/inference/test": { status: 500, body: { error: { code: "internal", message: "boom" } } } });
    renderPage("/ops/classify", <ClassifyPage />, "/ops/classify");
    const classify = chooseClip();
    press(classify);
    expect((await screen.findByText("Classification failed: boom")).closest('[role="alert"]')).not.toBeNull();
    await waitFor(() => expect(classify).toHaveFocus());
  });

  it.each([
    ["Generate", { status: 200, body: { data: { version: "v1", generated_at: "2026-06-01T00:00:00Z", components: [] } } }],
    ["Generate first version", { status: 404, body: { error: { code: "not_found", message: "none" } } }],
  ])("returns focus to Generate after pressing %s", async (name, current) => {
    stubFetch({
      "GET /api/v1/data-dictionary": current,
      "GET /api/v1/data-dictionary/versions": { body: { data: [] } },
      "POST /api/v1/data-dictionary": { body: { data: { version: "v2", entities: 1 } } },
    });
    renderPage("/ops/dictionary", <DictionaryPage />, "/ops/dictionary");
    press(await screen.findByRole("button", { name }));
    await screen.findByText("Generated v2 (1 entities)");
    await waitFor(() => expect(screen.getByRole("button", { name: "Generate" })).toHaveFocus());
  });

  function renderIntegrity(reports: unknown[]) {
    const done = integrityReport({ report_id: "r1" });
    stubFetch({
      "GET /api/v1/integrity-reports": { body: { data: reports } },
      "GET /api/v1/integrity-reports/r1": { body: { data: done } },
      "POST /api/v1/integrity-checks": { body: { data: { report_id: "r1", status: "running" } } },
      "POST /api/v1/media-events/m-1/requeue": { status: 409, body: { error: { code: "not_failed", message: "no" } } },
    });
    renderPage("/ops/integrity", <IntegrityPage />, "/ops/integrity");
  }

  it.each(["Run check", "Run first check"])("announces the finished check and returns focus after %s", async (name) => {
    renderIntegrity([]);
    press(await screen.findByRole("button", { name }));
    await screen.findByText("Check complete");
    expect(inStatus("Integrity check finished. 2 finding(s).")).not.toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: "Run check" })).toHaveFocus());
  });

  // A quick answer can re-enable "Run first check" before the browser has moved focus off it, so
  // focus is still on a button that is about to disappear (no ``blur`` here).
  it("leaves Run first check even if it never lost focus", async () => {
    renderIntegrity([]);
    const first = await screen.findByRole("button", { name: "Run first check" });
    first.focus();
    fireEvent.click(first);
    await screen.findByText("Check complete");
    await waitFor(() => expect(screen.getByRole("button", { name: "Run check" })).toHaveFocus());
  });

  it("leaves Generate first version even if it never lost focus", async () => {
    stubFetch({
      "GET /api/v1/data-dictionary": { status: 404, body: { error: { code: "not_found", message: "none" } } },
      "GET /api/v1/data-dictionary/versions": { body: { data: [] } },
      "POST /api/v1/data-dictionary": { body: { data: { version: "v2", entities: 1 } } },
    });
    renderPage("/ops/dictionary", <DictionaryPage />, "/ops/dictionary");
    const first = await screen.findByRole("button", { name: "Generate first version" });
    first.focus();
    fireEvent.click(first);
    await screen.findByText("Generated v2 (1 entities)");
    await waitFor(() => expect(screen.getByRole("button", { name: "Generate" })).toHaveFocus());
  });

  it("exposes the selected report, names each Requeue and keeps focus on it", async () => {
    renderIntegrity([integrityReport({ report_id: "r1" })]);
    const row = await screen.findByRole("button", { name: /finding/ });
    expect(row).not.toHaveAttribute("aria-current");
    fireEvent.click(row);
    expect(row).toHaveAttribute("aria-current", "true");
    const requeue = await screen.findByRole("button", { name: "Requeue m-1" });
    press(requeue);
    await screen.findByText("That clip is not in a failed state.");
    await waitFor(() => expect(requeue).toHaveFocus());
  });
});
