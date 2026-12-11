/** Map pin types and helpers for the house map (no Leaflet here, so importing it stays cheap). */

import type { House } from "../../../api/c1";

export interface MapPin {
  id: string;
  name: string;
  latitude: number;
  longitude: number;
  /** Second line in the pin's popup, e.g. the address. */
  detail?: string | null;
  /** "alert" draws a pulsing red pin: something needs attention at this house. */
  tone?: "default" | "alert";
}

export interface HouseMapProps {
  pins: MapPin[];
  /** Accessible name of the map region, e.g. "Map of houses". */
  label: string;
  height?: number;
  selectedId?: string | null;
  onSelect?: (id: string) => void;
  /** Picker mode: clicking the map or dragging the pin reports the new position. */
  onPick?: (latitude: number, longitude: number) => void;
}

type Located = { latitude: number; longitude: number };

export function hasPin<T extends { latitude?: number | null; longitude?: number | null }>(h: T): h is T & Located {
  return typeof h.latitude === "number" && typeof h.longitude === "number";
}

export function housePin(h: House & Located, tone: MapPin["tone"] = "default"): MapPin {
  return { id: h.house_id, name: h.name, latitude: h.latitude, longitude: h.longitude, detail: h.address, tone };
}

export function formatCoords(latitude: number, longitude: number): string {
  return `${latitude.toFixed(4)}, ${longitude.toFixed(4)}`;
}

/** Turn-by-turn directions to the house in the visitor's map app (opens in a new tab). */
export function directionsUrl(latitude: number, longitude: number): string {
  return `https://www.google.com/maps/dir/?api=1&destination=${latitude},${longitude}`;
}
