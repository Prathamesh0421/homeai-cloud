/** The Leaflet part of ``HouseMap`` (default export, loaded with React.lazy). */

import "leaflet/dist/leaflet.css";
import L from "leaflet";
import { useEffect, useMemo, useRef } from "react";
import { MapContainer, Marker, Popup, TileLayer, useMap, useMapEvents } from "react-leaflet";
import { directionsUrl, formatCoords, type HouseMapProps, type MapPin } from "./pins";

// San Jose (SJSU) when there is nothing to show yet, e.g. a new house in the picker.
const DEFAULT_CENTER: L.LatLngTuple = [37.3352, -121.8811];
const DEFAULT_ZOOM = 10;
const PIN_ZOOM = 14;

const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

function pinIcon(tone: MapPin["tone"], selected: boolean): L.DivIcon {
  const color = tone === "alert" ? "text-danger" : selected ? "text-ink" : "text-accent";
  const ring =
    tone === "alert"
      ? '<span class="absolute left-1/2 top-[13px] h-6 w-6 -translate-x-1/2 -translate-y-1/2 rounded-full bg-danger/40 motion-safe:animate-ping"></span>'
      : "";
  return L.divIcon({
    // Replaces Leaflet's default white box (`leaflet-div-icon`).
    className: "",
    html:
      `<span class="relative block h-9 w-7 ${color}">${ring}` +
      '<svg viewBox="0 0 28 36" class="relative h-9 w-7 drop-shadow" aria-hidden="true">' +
      '<path fill="currentColor" stroke="white" stroke-width="2" d="M14 1C7 1 1.5 6.4 1.5 13.3 1.5 22.6 14 35 14 35s12.5-12.4 12.5-21.7C26.5 6.4 21 1 14 1z"/>' +
      '<circle cx="14" cy="13.3" r="4.5" fill="white"/></svg></span>',
    iconSize: [28, 36],
    iconAnchor: [14, 35],
    popupAnchor: [0, -32],
  });
}

const round6 = (n: number) => Math.round(n * 1e6) / 1e6;

/** Centre the map on the pins: once when it opens, then only when a pin moves out of view. */
function FitView({ pins }: { pins: MapPin[] }) {
  const map = useMap();
  const first = useRef(true);
  const key = pins.map((p) => `${p.latitude},${p.longitude}`).join("|");
  useEffect(() => {
    if (pins.length === 0) return;
    const points = pins.map((p) => L.latLng(p.latitude, p.longitude));
    if (!first.current && points.every((p) => map.getBounds().contains(p))) return;
    first.current = false;
    if (points.length === 1) map.setView(points[0], Math.max(map.getZoom(), PIN_ZOOM));
    else map.fitBounds(L.latLngBounds(points), { padding: [32, 32], maxZoom: PIN_ZOOM });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` captures every pin position
  }, [key, map]);
  return null;
}

/** Leaflet measures its box once; re-measure when the card around it changes size. */
function KeepSized() {
  const map = useMap();
  useEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => map.invalidateSize());
    observer.observe(map.getContainer());
    return () => observer.disconnect();
  }, [map]);
  return null;
}

/** Zoom to the selected house (a table row or pin was clicked); skipped on first render. */
function FlyToSelected({ pins, selectedId }: { pins: MapPin[]; selectedId?: string | null }) {
  const map = useMap();
  const last = useRef(selectedId);
  useEffect(() => {
    if (selectedId === last.current) return;
    last.current = selectedId;
    const p = pins.find((x) => x.id === selectedId);
    if (!p) return;
    const zoom = Math.max(map.getZoom(), 16);
    // Jump instead of flying when the user asks the system for reduced motion.
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) map.setView([p.latitude, p.longitude], zoom);
    else map.flyTo([p.latitude, p.longitude], zoom, { duration: 0.8 });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only a new selection should move the map
  }, [selectedId, map]);
  return null;
}

function ClickToPick({ onPick }: { onPick: (latitude: number, longitude: number) => void }) {
  useMapEvents({
    click(e) {
      const p = e.latlng.wrap();
      onPick(round6(p.lat), round6(p.lng));
    },
  });
  return null;
}

export default function LeafletMap({ pins, label, height = 280, selectedId, onSelect, onPick }: HouseMapProps) {
  const icons = useMemo(
    () => new Map(pins.map((p) => [p.id, pinIcon(p.tone, p.id === selectedId)])),
    [pins, selectedId],
  );
  const start = pins[0];
  return (
    // `isolate` keeps Leaflet's z-indexes (up to 1000) below the app's dialogs and menus.
    <div role="region" aria-label={label} className="isolate overflow-hidden rounded-lg border border-border">
      <MapContainer
        center={start ? [start.latitude, start.longitude] : DEFAULT_CENTER}
        zoom={start ? PIN_ZOOM : DEFAULT_ZOOM}
        scrollWheelZoom={false}
        style={{ height, width: "100%" }}
        className={onPick ? "cursor-crosshair" : undefined}
      >
        <TileLayer url={TILES} attribution={ATTRIBUTION} />
        <FitView pins={pins} />
        <KeepSized />
        <FlyToSelected pins={pins} selectedId={selectedId} />
        {onPick && <ClickToPick onPick={onPick} />}
        {pins.map((p) => (
          <Marker
            key={p.id}
            position={[p.latitude, p.longitude]}
            icon={icons.get(p.id)}
            title={p.name}
            alt={p.name}
            draggable={!!onPick}
            eventHandlers={{
              click: () => onSelect?.(p.id),
              dragend: (e) => {
                const at = (e.target as L.Marker).getLatLng().wrap();
                onPick?.(round6(at.lat), round6(at.lng));
              },
            }}
          >
            {!onPick && (
              <Popup>
                <div className="space-y-0.5 text-sm">
                  <p className="font-semibold text-ink">{p.name}</p>
                  {p.detail && <p className="text-muted">{p.detail}</p>}
                  <p className="text-xs text-muted">{formatCoords(p.latitude, p.longitude)}</p>
                  <a href={directionsUrl(p.latitude, p.longitude)} target="_blank" rel="noopener noreferrer">
                    Directions
                  </a>
                </div>
              </Popup>
            )}
          </Marker>
        ))}
      </MapContainer>
    </div>
  );
}
