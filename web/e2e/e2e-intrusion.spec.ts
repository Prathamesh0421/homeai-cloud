/**
 * E2E-1 "Night-time intrusion at Maple St" UI steps (docs/05 §5–6).
 * API half: tests/integration/test_e2e_intrusion.py. Needs a seeded stack with
 * HANDOFF_MODE=call and demo_clips/glass_break.wav (E2E_BASE_URL, DEMO_PASSWORD).
 */
import { expect, test, type Page } from "@playwright/test";

import {
  MAPLE,
  OPS,
  OWNER,
  call,
  closeAlert,
  raiseAlert,
  signIn,
  type AlertDetail,
} from "./stack";

interface Settings {
  enabled_services: string[];
  quiet_start: string | null;
  quiet_end: string | null;
  sensitivity: string;
}

interface Contact {
  contact_id: string;
  name: string;
  priority: number;
}

function pad(n: number): string {
  return n.toString().padStart(2, "0");
}

/** Quiet window that includes *now* (scenario 22:00–07:00, shifted for any wall clock). */
function quietWindowAroundNow(): { start: string; end: string } {
  const now = new Date();
  const startH = (now.getHours() + 23) % 24;
  const endH = (now.getHours() + 1) % 24;
  return { start: `${pad(startH)}:00`, end: `${pad(endH)}:00` };
}

async function signOut(page: Page): Promise<void> {
  await page.locator("header").getByText(/@/).first().click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
}

test.describe.serial("E2E-1 night-time intrusion (UI)", () => {
  let alertId = "";
  let settingsBefore: Settings | null = null;
  let contactOrderBefore: string[] = [];

  test.afterAll(async ({ request }) => {
    if (alertId) await closeAlert(request, alertId);
    if (settingsBefore) {
      await call(request, "PUT", `/api/v1/houses/${MAPLE}/settings`, OWNER, {
        enabled_services: settingsBefore.enabled_services,
        quiet_start: settingsBefore.quiet_start,
        quiet_end: settingsBefore.quiet_end,
        sensitivity: settingsBefore.sensitivity,
      });
    }
    if (contactOrderBefore.length >= 2) {
      await call(request, "PUT", `/api/v1/houses/${MAPLE}/emergency-contacts/order`, OWNER, {
        contact_ids: contactOrderBefore,
      });
    }
  });

  test("owner sets quiet hours and contact order, then sees the intrusion alert", async ({
    page,
    request,
  }) => {
    settingsBefore = await call<Settings>(request, "GET", `/api/v1/houses/${MAPLE}/settings`, OWNER);
    const contacts = await call<Contact[]>(
      request,
      "GET",
      `/api/v1/houses/${MAPLE}/emergency-contacts`,
      OWNER,
    );
    expect(contacts.length, "Maple needs at least two emergency contacts").toBeGreaterThanOrEqual(2);
    contactOrderBefore = contacts.map((c) => c.contact_id);

    const quiet = quietWindowAroundNow();

    await signIn(page, OWNER);
    await page.goto("/home/settings");
    await expect(page.getByRole("heading", { name: /Emergency contacts/i })).toBeVisible();

    // Quiet hours around now (critical/high still bypass; matches API E2E-1 setup).
    await page.getByLabel("Quiet start").fill(quiet.start);
    await page.getByLabel("Quiet end").fill(quiet.end);
    await page.getByRole("button", { name: "high", exact: true }).click();
    const save = page.getByRole("button", { name: "Save", exact: true });
    await expect(save).toBeEnabled();
    await save.click();
    await expect(page.getByText(/Settings saved|saved/i).first()).toBeVisible({ timeout: 10_000 });

    // Keyboard reorder: move first contact down (priority order for emails).
    const handle = page.getByRole("button", { name: /Reorder .* Use up and down arrows/i }).first();
    await handle.focus();
    await handle.press("ArrowDown");

    // Raise glass_break through the real pipeline (device uploader → C3 → C2).
    alertId = await raiseAlert(request);
    const alert = await call<AlertDetail>(request, "GET", `/api/v1/alerts/${alertId}`, OWNER);
    expect(alert.status).toBe("open");

    // Home Overview lists the alert within ~15 s (docs/05 §5).
    await page.goto("/home/overview");
    const row = page.locator(`a[href="/alerts/${alertId}"]`).first();
    await expect(row).toBeVisible({ timeout: 15_000 });
    await row.click();
    await expect(page).toHaveURL(new RegExp(`/alerts/${alertId}$`));
    await expect(page.getByRole("heading", { name: alert.alert_type_name, level: 1 })).toBeVisible();

    const acknowledge = page.getByRole("button", { name: "Acknowledge" });
    const resolve = page.getByRole("button", { name: "Resolve", exact: true });
    await acknowledge.click();
    await expect(acknowledge).toBeDisabled();
    await page.getByLabel(/^Note/).fill("E2E-1: checked after quiet-hours intrusion");
    await resolve.click();
    await expect(page.getByText("This alert is closed; no further actions.")).toBeVisible();
    expect((await call<AlertDetail>(request, "GET", `/api/v1/alerts/${alertId}`, OWNER)).status).toBe(
      "resolved",
    );

    // Ops dashboard still shows the alert under recent alerts.
    await signOut(page);
    await signIn(page, OPS);
    await page.goto("/ops/dashboard");
    await expect(page.locator(`a[href="/alerts/${alertId}"]`).first()).toBeVisible({
      timeout: 15_000,
    });
  });
});
