/** Simulate panel: uploads through the room's audio feed, then the room tile shows what the AI heard. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { FEED, HOUSE, ROOM, feed, house, page, renderPage, signIn, stubFetch } from "../testing";
import { SimulatePanel, feedForRoom } from "./SimulatePanel";

const BEDROOM = "33333333-0000-0000-0000-00000000a102";
const MEDIA = "aaaaaaaa-0000-4000-8000-000000000001";
const ROOMS = {
  data: [
    { room_id: ROOM, house_id: HOUSE, name: "Kitchen", room_type: "kitchen", created_at: "" },
    { room_id: BEDROOM, house_id: HOUSE, name: "Bedroom 1", room_type: "bedroom", created_at: "" },
  ],
};

beforeEach(() => {
  sessionStorage.clear();
  signIn();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function routes(clipStatus: string, topLabel: string | null) {
  return {
    [`GET /api/v1/houses/${HOUSE}/rooms`]: { body: ROOMS },
    "GET /api/v1/feeds": { body: page([feed({ room_id: ROOM, is_enabled: true, media_kind: "audio" })]) },
    "GET /demo-sounds/glass_break.wav": { body: "RIFF" },
    "POST /api/v1/ingest/clip": { status: 201, body: { data: { media_id: MEDIA, status: "queued", s3_key: "k", duplicate: false } } },
    [`GET /api/v1/clips/${MEDIA}`]: { body: { data: { media_id: MEDIA, status: clipStatus, top_label: topLabel } } },
  };
}

describe("Simulate panel", () => {
  it("uploads the sound through the room's feed and shows what the AI heard", async () => {
    const { calls } = stubFetch(routes("analyzed", "glass_break"));
    renderPage("/x", <SimulatePanel house={house()} />, "/x");

    await screen.findByRole("option", { name: "Kitchen" });
    fireEvent.change(screen.getByLabelText("Room"), { target: { value: ROOM } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Simulate" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Simulate" }));

    const kitchen = await screen.findByRole("button", { name: /Kitchen/ });
    expect(await within(kitchen).findByText("Heard: Glass break")).toBeInTheDocument();
    expect(within(kitchen).getByText("Sent: Glass break")).toBeInTheDocument();
    const upload = calls.find((c) => c.method === "POST");
    expect((upload?.body as FormData).get("feed_id")).toBe(FEED);
  });

  it("says when a room has no audio feed and keeps Simulate off", async () => {
    stubFetch(routes("queued", null));
    renderPage("/x", <SimulatePanel house={house()} />, "/x");
    await screen.findByRole("option", { name: "Bedroom 1" });
    fireEvent.change(screen.getByLabelText("Room"), { target: { value: BEDROOM } });
    expect(await screen.findByText(/Bedroom 1 has no enabled audio feed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Simulate" })).toBeDisabled();
  });

  it("says nothing alarming was heard when the AI finds no home label", async () => {
    stubFetch(routes("analyzed", "none"));
    renderPage("/x", <SimulatePanel house={house()} />, "/x");
    await screen.findByRole("option", { name: "Kitchen" });
    fireEvent.change(screen.getByLabelText("Room"), { target: { value: ROOM } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Simulate" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Simulate" }));
    expect(await screen.findByText("Heard nothing alarming")).toBeInTheDocument();
  });

  it("uses a picked file instead of the Sound choice, and says so", async () => {
    const { calls } = stubFetch(routes("analyzed", "none"));
    renderPage("/x", <SimulatePanel house={house()} />, "/x");
    await screen.findByRole("option", { name: "Kitchen" });
    fireEvent.change(screen.getByLabelText("Room"), { target: { value: ROOM } });
    const clip = new File(["RIFF"], "silence.wav", { type: "audio/wav" });
    fireEvent.change(screen.getByLabelText(/Or use your own clip/), { target: { files: [clip] } });

    expect(screen.getByLabelText("Sound")).toBeDisabled();
    expect(screen.getByText(/Using your clip/)).toHaveTextContent("Using your clip silence.wav instead of the Sound choice.");
    fireEvent.click(screen.getByRole("button", { name: "Simulate" }));

    const kitchen = await screen.findByRole("button", { name: /Kitchen/ });
    expect(await within(kitchen).findByText("Heard nothing alarming")).toBeInTheDocument();
    expect(within(kitchen).getByText("Sent: silence.wav")).toBeInTheDocument();
    const upload = calls.find((c) => c.method === "POST");
    expect(((upload?.body as FormData).get("file") as File).name).toBe("silence.wav");
    expect(calls.some((c) => c.url.startsWith("/demo-sounds/"))).toBe(false);
  });

  it("goes back to the built-in sounds when the picked file is cleared", async () => {
    stubFetch(routes("queued", null));
    renderPage("/x", <SimulatePanel house={house()} />, "/x");
    await screen.findByRole("option", { name: "Kitchen" });
    const clip = new File(["RIFF"], "silence.wav", { type: "audio/wav" });
    fireEvent.change(screen.getByLabelText(/Or use your own clip/), { target: { files: [clip] } });
    fireEvent.click(screen.getByRole("button", { name: "✕ Use built-in sounds" }));

    expect(screen.getByLabelText("Sound")).toBeEnabled();
    expect(screen.queryByText(/Using your clip/)).not.toBeInTheDocument();
  });

  it("picks only an enabled, unarchived audio feed in the room", () => {
    const feeds = [
      feed({ feed_id: "a", room_id: ROOM, is_enabled: false, media_kind: "audio" }),
      feed({ feed_id: "b", room_id: ROOM, is_enabled: true, media_kind: "video" }),
      feed({ feed_id: "c", room_id: ROOM, is_enabled: true, media_kind: "audio" }),
    ];
    expect(feedForRoom(feeds, ROOM)?.feed_id).toBe("c");
    expect(feedForRoom(feeds, BEDROOM)).toBeUndefined();
  });
});
