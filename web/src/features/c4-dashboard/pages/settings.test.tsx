/**
 * Quiet-hours time inputs must serialize as HH:MM for PUT /houses/{id}/settings
 * (TimeStr pattern). Appending :00 caused a 422 on every Settings save that
 * touched the time fields.
 */

import { describe, expect, it } from "vitest";
import { fromTimeInput } from "./SettingsPage";

describe("fromTimeInput", () => {
  it("keeps HH:MM so an edited quiet time is sent as the contract expects", () => {
    expect(fromTimeInput("21:00")).toBe("21:00");
    expect(fromTimeInput("09:30")).toBe("09:30");
  });

  it("strips seconds if the browser supplies HH:MM:SS", () => {
    expect(fromTimeInput("21:00:00")).toBe("21:00");
  });

  it("returns null for a cleared time field", () => {
    expect(fromTimeInput("")).toBeNull();
    expect(fromTimeInput("   ")).toBeNull();
  });
});
