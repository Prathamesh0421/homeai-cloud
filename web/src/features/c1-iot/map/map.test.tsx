/** House map: pins on the Houses page, the location picker and address search in the house form,
 * HouseLocation. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import L from "leaflet";
import { GEOCODER_URL, resetAddressSearchThrottle } from "../../../api/c1";
import HousesPage from "../houses/HousesPage";
import { HOUSE, house, page, renderPage, signIn, stubFetch } from "../testing";
import { HouseLocation } from "./HouseLocation";

const OAK = "22222222-0000-0000-0000-0000000000a2";
const MAPLE_PIN = { latitude: 37.3022, longitude: -121.8995 };

beforeEach(() => {
  sessionStorage.clear();
  signIn();
  resetAddressSearchThrottle();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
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

  it("flies the map to a house when its row is clicked, not on first render", async () => {
    const flyTo = vi.spyOn(L.Map.prototype, "flyTo").mockReturnThis();
    stubFetch({
      "GET /api/v1/houses": {
        body: page([house(MAPLE_PIN), house({ house_id: OAK, name: "Oak Ave", latitude: 37.3688, longitude: -122.0363 })]),
      },
    });
    renderPage("/iot/houses", <HousesPage />, "/iot/houses");
    await screen.findByRole("region", { name: "Map of houses" });
    expect(flyTo).not.toHaveBeenCalled();

    fireEvent.click(within(screen.getByRole("table")).getByRole("button", { name: /Oak Ave/ }));
    await waitFor(() => expect(flyTo).toHaveBeenCalledTimes(1));
    expect(flyTo.mock.calls[0][0]).toEqual([37.3688, -122.0363]);
    expect(flyTo.mock.calls[0][1]).toBeGreaterThanOrEqual(16);

    // Collapsing the row (no house selected) leaves the map where it is.
    fireEvent.click(within(screen.getByRole("table")).getByRole("button", { name: /Oak Ave/ }));
    await screen.findByText("Click a house to see and manage its rooms.");
    expect(flyTo).toHaveBeenCalledTimes(1);
  });

  it("jumps instead of flying when reduced motion is asked for", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q }));
    const flyTo = vi.spyOn(L.Map.prototype, "flyTo").mockReturnThis();
    const setView = vi.spyOn(L.Map.prototype, "setView");
    stubFetch({
      "GET /api/v1/houses": {
        body: page([house(MAPLE_PIN), house({ house_id: OAK, name: "Oak Ave", latitude: 37.3688, longitude: -122.0363 })]),
      },
    });
    renderPage("/iot/houses", <HousesPage />, "/iot/houses");
    await screen.findByRole("region", { name: "Map of houses" });
    setView.mockClear();

    fireEvent.click(within(screen.getByRole("table")).getByRole("button", { name: /Oak Ave/ }));
    await waitFor(() => expect(setView).toHaveBeenCalledWith([37.3688, -122.0363], expect.any(Number)));
    expect(flyTo).not.toHaveBeenCalled();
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

describe("Address search", () => {
  const SJSU = {
    display_name: "San José State University, 1, Washington Square, San Jose, California, 95192, United States",
    lat: "37.3351874",
    lon: "-121.8810711",
  };

  async function openAddForm(routes: Parameters<typeof stubFetch>[0]) {
    const stub = stubFetch({
      "GET /api/v1/houses": { body: page([]) },
      "POST /api/v1/houses": { status: 201, body: { data: house({ name: "Elm Ct" }) } },
      ...routes,
    });
    renderPage("/iot/houses", <HousesPage />, "/iot/houses");
    fireEvent.click((await screen.findAllByRole("button", { name: "+ Add house" }))[0]);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Elm Ct" } });
    return stub;
  }

  it("searches the Address box, pins the picked match and saves its coordinates", async () => {
    const { calls, fetchMock } = await openAddForm({ [`GET ${GEOCODER_URL}`]: { body: [SJSU] } });
    fireEvent.change(screen.getByLabelText("Address (optional)"), { target: { value: "1 Washington Sq, San Jose" } });
    expect(screen.getByLabelText("Search address")).toHaveValue("1 Washington Sq, San Jose");
    fireEvent.click(screen.getByRole("button", { name: "Find on map" }));

    const matches = await screen.findByRole("list", { name: "Address matches" });
    fireEvent.click(within(matches).getByRole("button", { name: /San José State University/ }));

    expect(screen.getByLabelText("Latitude")).toHaveValue(37.335187);
    expect(screen.getByLabelText("Longitude")).toHaveValue(-121.881071);
    expect(screen.getByRole("status")).toHaveTextContent("Pinned: San José State University");
    // The typed address is kept, not replaced by the match's long label.
    expect(screen.getByLabelText("Address (optional)")).toHaveValue("1 Washington Sq, San Jose");

    const geo = calls.find((c) => c.url.startsWith(GEOCODER_URL))!;
    const params = new URL(geo.url).searchParams;
    expect([params.get("q"), params.get("format"), params.get("limit")]).toEqual([
      "1 Washington Sq, San Jose",
      "jsonv2",
      "5",
    ]);
    // The HomeAI token never goes to the third-party geocoder.
    const init = fetchMock.mock.calls.find(([url]) => String(url).startsWith(GEOCODER_URL))![1] as RequestInit;
    expect(JSON.stringify(init.headers ?? {})).not.toMatch(/authorization/i);

    fireEvent.click(screen.getByRole("button", { name: "Add house" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({
      address: "1 Washington Sq, San Jose",
      latitude: 37.335187,
      longitude: -121.881071,
    });
  });

  it("fills an empty Address box with the picked place", async () => {
    await openAddForm({ [`GET ${GEOCODER_URL}`]: { body: [SJSU] } });
    fireEvent.change(screen.getByLabelText("Search address"), { target: { value: "SJSU" } });
    fireEvent.click(screen.getByRole("button", { name: "Find on map" }));
    fireEvent.click(await screen.findByRole("button", { name: /San José State University/ }));
    expect(screen.getByLabelText("Address (optional)")).toHaveValue(SJSU.display_name);
  });

  it("searches on Enter without submitting the house form", async () => {
    const { calls } = await openAddForm({ [`GET ${GEOCODER_URL}`]: { body: [SJSU] } });
    const box = screen.getByLabelText("Search address");
    fireEvent.change(box, { target: { value: "1 Washington Sq" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByRole("list", { name: "Address matches" })).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("says so when nothing matches, the search fails, or the text is too short", async () => {
    let reply: { status?: number; body?: unknown } = { body: [] };
    const { calls } = await openAddForm({ [`GET ${GEOCODER_URL}`]: () => reply });
    const box = screen.getByLabelText("Search address");

    fireEvent.change(box, { target: { value: "zz" } });
    fireEvent.click(screen.getByRole("button", { name: "Find on map" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Type at least 3 characters");
    expect(calls.some((c) => c.url.startsWith(GEOCODER_URL))).toBe(false);

    fireEvent.change(box, { target: { value: "Nowhere Lane 999" } });
    fireEvent.click(screen.getByRole("button", { name: "Find on map" }));
    expect(await screen.findByText(/No places found for “Nowhere Lane 999”/)).toBeInTheDocument();

    resetAddressSearchThrottle();
    reply = { status: 503, body: {} };
    fireEvent.click(screen.getByRole("button", { name: "Find on map" }));
    expect(await screen.findByText(/Address search is unavailable right now/)).toBeInTheDocument();
    expect(screen.getByLabelText("Latitude")).toHaveValue(null);
  });
});
