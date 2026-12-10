/** House map: pins on the Houses page, the location picker in the house form, HouseLocation. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import HousesPage from "../houses/HousesPage";
import { HOUSE, house, page, renderPage, signIn, stubFetch } from "../testing";
import { HouseLocation } from "./HouseLocation";

const OAK = "22222222-0000-0000-0000-0000000000a2";
const MAPLE_PIN = { latitude: 37.3022, longitude: -121.8995 };

beforeEach(() => {
  sessionStorage.clear();
  signIn();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Houses page map", () => {
  it("pins the houses that have a location and lists the rest as not set", async () => {
    stubFetch({
      "GET /api/v1/houses": {
        body: page([house(MAPLE_PIN), house({ house_id: OAK, name: "Oak Ave" })]),
      },
    });
    renderPage("/iot/houses", <HousesPage />, "/iot/houses");

    expect(await screen.findByRole("region", { name: "Map of houses" })).toBeInTheDocument();
    expect(screen.getByText(/1 of 2 houses have a location/)).toBeInTheDocument();
    expect(screen.getByText("37.3022, -121.8995")).toBeInTheDocument();
    expect(screen.getByText("Not set")).toBeInTheDocument();
  });

  it("says so when no house has a location yet", async () => {
    stubFetch({ "GET /api/v1/houses": { body: page([house()]) } });
    renderPage("/iot/houses", <HousesPage />, "/iot/houses");
    expect(await screen.findByText(/No house has a location yet/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Map of houses" })).not.toBeInTheDocument();
  });
});

describe("House form location", () => {
  it("rejects a lone latitude, then sends both coordinates", async () => {
    const { calls } = stubFetch({
      "GET /api/v1/houses": { body: page([]) },
      "POST /api/v1/houses": { status: 201, body: { data: house({ name: "Elm Ct", ...MAPLE_PIN }) } },
    });
    renderPage("/iot/houses", <HousesPage />, "/iot/houses");
    fireEvent.click((await screen.findAllByRole("button", { name: "+ Add house" }))[0]);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Elm Ct" } });
    fireEvent.change(screen.getByLabelText("Latitude"), { target: { value: "37.3022" } });
    fireEvent.click(screen.getByRole("button", { name: "Add house" }));

    expect(await screen.findByText("Enter a longitude too, or clear the location.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    fireEvent.change(screen.getByLabelText("Longitude"), { target: { value: "-121.8995" } });
    fireEvent.click(screen.getByRole("button", { name: "Add house" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ name: "Elm Ct", ...MAPLE_PIN });
  });

  it("rejects an out-of-range latitude", async () => {
    stubFetch({ "GET /api/v1/houses": { body: page([house()]) } });
    renderPage("/iot/houses", <HousesPage />, "/iot/houses");
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Latitude"), { target: { value: "95" } });
    fireEvent.change(screen.getByLabelText("Longitude"), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Latitude must be between -90 and 90.")).toBeInTheDocument();
  });

  it("clears a house's location with Clear", async () => {
    const { calls } = stubFetch({
      "GET /api/v1/houses": { body: page([house(MAPLE_PIN)]) },
      [`PATCH /api/v1/houses/${HOUSE}`]: { body: { data: house() } },
    });
    renderPage("/iot/houses", <HousesPage />, "/iot/houses");
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    expect(screen.getByLabelText("Latitude")).toHaveValue(37.3022);
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({ latitude: null, longitude: null });
  });
});

describe("HouseLocation", () => {
  it("shows the house on a map with a directions link", async () => {
    stubFetch({ [`GET /api/v1/houses/${HOUSE}`]: { body: { data: house({ ...MAPLE_PIN, address: "Maple St" }) } } });
    renderPage("/x", <HouseLocation houseId={HOUSE} alert />, "/x");

    expect(await screen.findByRole("region", { name: "Map showing Maple St" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Get directions" })).toHaveAttribute(
      "href",
      "https://www.google.com/maps/dir/?api=1&destination=37.3022,-121.8995",
    );
    expect(screen.getByText(/Maple St · 37\.3022, -121\.8995/)).toBeInTheDocument();
  });

  it("explains when the house has no location", async () => {
    stubFetch({ [`GET /api/v1/houses/${HOUSE}`]: { body: { data: house() } } });
    renderPage("/x", <HouseLocation houseId={HOUSE} />, "/x");
    expect(await screen.findByText(/No location set for Maple St yet/)).toBeInTheDocument();
  });

  it("says the location is unavailable when C1 cannot be reached", async () => {
    stubFetch({
      [`GET /api/v1/houses/${HOUSE}`]: { status: 503, body: { error: { code: "unavailable", message: "down" } } },
    });
    renderPage("/x", <HouseLocation houseId={HOUSE} />, "/x");
    expect(await screen.findByText(/Location unavailable/)).toBeInTheDocument();
  });
});
