/**
 * C3 e2e (docs/08 §6): create a model version -> evaluate -> activate -> roll back, as cloud staff.
 * Runs against a full, seeded stack with the gateway and the built web app. Not part of CI.
 *
 * Prerequisite: the evaluation set `eval-v1` must be in the stack's S3, or Evaluate fails. The seed
 * does not upload it. For the local Docker stack, from the repo root:
 *
 *   AWS_ENDPOINT_URL=http://localhost:4566 AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test \
 *     S3_BUCKET=homeai-local python scripts/upload_eval_set.py
 *
 * Run it alone: activating changes the live model for every worker, so no other spec, test or load
 * run may use the stack at the same time.
 *
 *   E2E_BASE_URL=http://localhost:8080 npm run e2e -- c3-model-activate
 *
 * Whatever happens, the originally active model is activated again afterwards (through the API, so
 * a broken page cannot leave the stack on the wrong model). Each run leaves one retired version in
 * the model list, because versions cannot be deleted (a run that fails before activating leaves it
 * registered or evaluated instead).
 */
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { OPS, call, signIn } from "./stack";

interface Model {
  model_id: string;
  name: string;
  version: string;
}

const activeModel = (api: APIRequestContext) => call<Model>(api, "GET", "/api/v1/models/active", OPS);

/** The small line of the Models page's "Active model" tile, which carries the version. */
const activeTileVersion = (page: Page) =>
  page.getByText("Active model", { exact: true }).locator("..").locator("> div").nth(2);

test.describe("C3 model activation", () => {
  let original: Model | undefined;

  test.beforeAll(async ({ request }) => {
    original = await activeModel(request);
  });

  test.afterAll(async ({ request }) => {
    if (!original) return;
    if ((await activeModel(request)).model_id !== original.model_id) {
      await call(request, "POST", `/api/v1/models/${original.model_id}/activate`, OPS, { confirm: true });
      console.log(`restored ${original.name} ${original.version} through the API`);
    }
    expect((await activeModel(request)).model_id, "the stack ends on the model it started on").toBe(
      original.model_id,
    );
  });

  test("ops creates, evaluates, activates and rolls back a model version", async ({ page, request }) => {
    const { model_id: originalId, name, version: originalVersion } = original!;
    const version = `1.1.${Date.now() % 100_000_000}`;

    await signIn(page, OPS);
    await page.goto("/ops/models");
    await expect(activeTileVersion(page)).toHaveText(`version ${originalVersion}`);

    await page.getByRole("button", { name: "New version" }).click();
    const create = page.getByRole("dialog", { name: "New model version" });
    await create.getByLabel("Version").fill(version);
    await create.getByRole("button", { name: "Create" }).click();
    await expect(page.getByRole("heading", { level: 1, name: `${name} ${version}` })).toBeVisible();

    await page.getByRole("button", { name: "Evaluate", exact: true }).click();
    await expect(page.getByText("Evaluation complete")).toBeVisible({ timeout: 90_000 });

    const activate = page.getByRole("button", { name: "Activate", exact: true });
    await expect(activate).toBeEnabled();
    await activate.click();
    await page
      .getByRole("dialog", { name: "Activate this model?" })
      .getByRole("button", { name: "Activate", exact: true })
      .click();
    await expect(page.getByText("Model activated")).toBeVisible();
    await expect(page.getByRole("button", { name: "Active", exact: true })).toBeDisabled();
    await expect.poll(async () => (await activeModel(request)).version).toBe(version);

    // The original version is now retired: its button offers the rollback.
    await page.goto("/ops/models");
    await expect(activeTileVersion(page)).toHaveText(`version ${version}`);
    await page.getByRole("button", { name: `${name} ${originalVersion}`, exact: true }).click();
    const rollBack = page.getByRole("button", { name: "Roll back to this version", exact: true });
    await expect(rollBack).toBeEnabled();
    await rollBack.click();
    await page
      .getByRole("dialog", { name: "Roll back this model?" })
      .getByRole("button", { name: "Roll back to this version", exact: true })
      .click();
    await expect(page.getByText("Model activated")).toBeVisible();
    await expect.poll(async () => (await activeModel(request)).model_id).toBe(originalId);
    await expect(page.getByRole("button", { name: "Active", exact: true })).toBeDisabled();
  });
});
