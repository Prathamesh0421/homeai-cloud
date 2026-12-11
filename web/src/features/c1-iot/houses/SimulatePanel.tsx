/**
 * Simulate a device upload (Houses and Rooms, demo aid): pick a room and a sound, and the panel
 * uploads a real demo clip through that room's enabled audio feed (POST /ingest/clip), exactly as
 * a device would. Detection and alerting downstream are real; only "which device sent it" is not.
 *
 * Sounds come from `/demo-sounds/<file>.wav` (web/public/demo-sounds, git-ignored: run
 * `scripts/fetch_demo_clips.sh web/public/demo-sounds`). A picked file replaces the Sound choice
 * (the Sound box greys out until the file is cleared).
 *
 * The room grid shows, per room, what was last sent and what the AI heard in it (GET /clips/{id}).
 */

import { useRef, useState } from "react";
import { useMutation, useQueries, useQuery } from "@tanstack/react-query";
import {
  c1Keys,
  getClip,
  listFeeds,
  listRooms,
  uploadClip,
  type Feed,
  type House,
  type Room,
} from "../../../api/c1";
import { Button, Field } from "../../../shared";
import { Card, selectClass } from "../components";
import { errorText, labelText } from "../format";

export const DEMO_SOUNDS = [
  { file: "glass_break", label: "Glass break" },
  { file: "scream", label: "Scream" },
  { file: "smoke_alarm", label: "Smoke alarm" },
  { file: "thud", label: "Fall / thud" },
  { file: "cough", label: "Cough" },
  { file: "dog", label: "Dog bark" },
  { file: "speech", label: "Speech (normal)" },
] as const;

const POLL_MS = 2_000;

/** What a room was last sent: the clip id and a label for the tile ("Glass break", "silence.wav"). */
interface SentClip {
  mediaId: string;
  sent: string;
}

/** The room's enabled audio feed that a simulated upload goes through. */
export function feedForRoom(feeds: Feed[], roomId: string): Feed | undefined {
  return feeds.find((f) => f.room_id === roomId && f.is_enabled && f.media_kind === "audio" && !f.archived_at);
}

async function loadSound(file: string, picked: File | null): Promise<Blob> {
  if (picked) return picked;
  const resp = await fetch(`/demo-sounds/${file}.wav`);
  const type = resp.headers.get("content-type") ?? "";
  if (!resp.ok || type.includes("text/html")) {
    throw new Error("Demo sound not found. Run scripts/fetch_demo_clips.sh web/public/demo-sounds, or choose a file.");
  }
  return resp.blob();
}

export function SimulatePanel({ house }: { house: House }) {
  const rooms = useQuery({ queryKey: c1Keys.rooms(house.house_id), queryFn: () => listRooms(house.house_id) });
  const feedFilters = { houseId: house.house_id, pageSize: 100 };
  const feeds = useQuery({ queryKey: c1Keys.feeds(feedFilters), queryFn: () => listFeeds(feedFilters) });
  const [roomId, setRoomId] = useState("");
  const [sound, setSound] = useState<string>(DEMO_SOUNDS[0].file);
  const [picked, setPicked] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  // Last simulated clip per room.
  const [clips, setClips] = useState<Record<string, SentClip>>({});
  const soundLabel = DEMO_SOUNDS.find((s) => s.file === sound)?.label ?? sound;

  function clearPicked() {
    setPicked(null);
    if (fileInput.current) fileInput.current.value = "";
  }

  const roomList = rooms.data ?? [];
  const feedList = feeds.data?.data ?? [];
  const room = roomList.find((r) => r.room_id === roomId);
  const feed = room ? feedForRoom(feedList, room.room_id) : undefined;

  const simulate = useMutation({
    mutationFn: async () => {
      const sent = picked ? picked.name : soundLabel;
      const file = await loadSound(sound, picked);
      const res = await uploadClip({
        feedId: feed!.feed_id,
        mediaKind: "audio",
        capturedAt: new Date().toISOString(),
        file: file instanceof File ? file : new File([file], `${sound}.wav`, { type: "audio/wav" }),
      });
      return { res, sent };
    },
    onSuccess: ({ res, sent }) => setClips((c) => ({ ...c, [roomId]: { mediaId: res.media_id, sent } })),
  });

  const results = useQueries({
    queries: Object.entries(clips).map(([, c]) => ({
      queryKey: c1Keys.clip(c.mediaId),
      queryFn: () => getClip(c.mediaId),
      refetchInterval: (q: { state: { data?: { status: string } } }) =>
        q.state.data?.status === "analyzed" || q.state.data?.status === "failed" ? false : POLL_MS,
    })),
  });
  const clipByRoom = new Map(Object.keys(clips).map((id, i) => [id, results[i]?.data]));

  return (
    <Card title={`Simulate a device in ${house.name}`}>
      <div className="space-y-4">
        <p className="text-xs text-muted">
          Sends a real demo recording through the room's audio feed, as a device would. The AI and alerts that
          follow are real.
        </p>
        <div className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <Field label="Room" name="sim-room">
            <select id="sim-room" className={selectClass} value={roomId} onChange={(e) => setRoomId(e.target.value)}>
              <option value="">Choose…</option>
              {roomList.map((r) => (
                <option key={r.room_id} value={r.room_id}>
                  {r.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Sound" name="sim-sound">
            <select
              id="sim-sound"
              className={`${selectClass} disabled:cursor-not-allowed disabled:opacity-50`}
              value={sound}
              disabled={!!picked}
              title={picked ? `Using your clip ${picked.name} instead` : undefined}
              onChange={(e) => setSound(e.target.value)}
            >
              {DEMO_SOUNDS.map((s) => (
                <option key={s.file} value={s.file}>
                  {s.label}
                </option>
              ))}
            </select>
          </Field>
          <Button onClick={() => simulate.mutate()} disabled={!feed || simulate.isPending}>
            {simulate.isPending ? "Sending…" : "Simulate"}
          </Button>
        </div>
        <Field label="Or use your own clip (wav/mp3, optional)" name="sim-file">
          <input
            id="sim-file"
            ref={fileInput}
            type="file"
            accept=".wav,.mp3,audio/wav,audio/mpeg"
            className="block w-full text-sm text-ink"
            onChange={(e) => setPicked(e.target.files?.[0] ?? null)}
          />
        </Field>
        {picked && (
          <p className="flex flex-wrap items-center gap-2 rounded-md border border-accent/30 bg-accent-soft px-3 py-2 text-xs text-ink">
            <span>
              Using your clip <strong>{picked.name}</strong> instead of the Sound choice.
            </span>
            <button type="button" className="font-medium underline" onClick={clearPicked}>
              ✕ Use built-in sounds
            </button>
          </p>
        )}
        {room && !feed && (
          <p className="text-xs text-warning">{room.name} has no enabled audio feed. Add or enable one on Camera feeds.</p>
        )}
        {simulate.isError && (
          <p role="alert" className="text-sm text-danger">
            {errorText(simulate.error)}
          </p>
        )}
        <RoomGrid rooms={roomList} feeds={feedList} selectedId={roomId} onSelect={setRoomId} clips={clips} clipByRoom={clipByRoom} />
      </div>
    </Card>
  );
}

interface RoomGridProps {
  rooms: Room[];
  feeds: Feed[];
  selectedId: string;
  onSelect: (roomId: string) => void;
  clips: Record<string, SentClip>;
  clipByRoom: Map<string, { status: string; top_label?: string | null } | undefined>;
}

/** One tile per room: idle, sending to the AI, or what the AI heard (red for an emergency sound). */
export function RoomGrid({ rooms, feeds, selectedId, onSelect, clips, clipByRoom }: RoomGridProps) {
  const ALARMING = ["glass", "scream", "smoke", "alarm", "thud", "fall", "siren", "shatter", "crash"];
  return (
    <ul aria-label="Rooms" className="grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
      {rooms.map((r) => {
        const sent = clips[r.room_id];
        const clip = clipByRoom.get(r.room_id);
        const heard = clip?.status === "analyzed" ? clip.top_label : null;
        const alarming = !!heard && ALARMING.some((w) => heard.toLowerCase().includes(w));
        const hasFeed = !!feedForRoom(feeds, r.room_id);
        const tone = alarming
          ? "border-danger bg-danger-soft"
          : r.room_id === selectedId
            ? "border-accent bg-accent-soft"
            : "border-border bg-surface";
        return (
          <li key={r.room_id}>
            <button
              type="button"
              onClick={() => onSelect(r.room_id)}
              aria-pressed={r.room_id === selectedId}
              className={`relative min-h-[6.5rem] w-full rounded-lg border p-3 text-left transition-colors ${tone}`}
            >
              {alarming && (
                <span className="absolute right-2 top-2 h-2.5 w-2.5 rounded-full bg-danger motion-safe:animate-ping" />
              )}
              <span className="block text-sm font-medium text-ink">{r.name}</span>
              <span className="block text-xs text-muted">{labelText(r.room_type)}</span>
              {hasFeed && sent && (
                <span className="mt-2 block truncate text-xs text-muted" title={sent.sent}>
                  Sent: {sent.sent}
                </span>
              )}
              <span className={`${sent ? "" : "mt-2 "}block text-xs ${alarming ? "font-semibold text-danger" : "text-muted"}`}>
                {!hasFeed
                  ? "No audio feed"
                  : !sent
                    ? "Quiet"
                    : !clip || clip.status === "queued" || clip.status === "processing"
                      ? "AI listening…"
                      : clip.status === "failed"
                        ? "AI could not process the clip"
                        : !heard || heard === "none"
                          ? "Heard nothing alarming"
                          : `Heard: ${labelText(heard)}`}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
