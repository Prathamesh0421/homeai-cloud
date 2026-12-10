/** House location in the Add / Edit house form: type the coordinates, click the map, drag the pin,
 * or use the browser's current position. Values stay strings until the form validates them. */

import { useState } from "react";
import { Button, Field } from "../../../shared";
import { inputClass } from "../components";
import { HouseMap } from "../map/HouseMap";

export interface LocationPickerProps {
  latitude: string;
  longitude: string;
  onChange: (latitude: string, longitude: string) => void;
  errors: Record<string, string>;
}

/** The pin to draw, or null while either box is empty or out of range. */
export function parsePin(latitude: string, longitude: string): { latitude: number; longitude: number } | null {
  if (!latitude.trim() || !longitude.trim()) return null;
  const lat = Number(latitude);
  const lng = Number(longitude);
  if (!Number.isFinite(lat) || !Number.isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) return null;
  return { latitude: lat, longitude: lng };
}

export function LocationPicker({ latitude, longitude, onChange, errors }: LocationPickerProps) {
  const [locating, setLocating] = useState(false);
  const [geoError, setGeoError] = useState<string | null>(null);
  const pin = parsePin(latitude, longitude);

  function locateMe() {
    if (!("geolocation" in navigator)) {
      setGeoError("This browser cannot share its location.");
      return;
    }
    setLocating(true);
    setGeoError(null);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLocating(false);
        onChange(pos.coords.latitude.toFixed(6), pos.coords.longitude.toFixed(6));
      },
      (err) => {
        setLocating(false);
        setGeoError(
          err.code === err.PERMISSION_DENIED
            ? "Location permission was denied. Click the map instead."
            : "Could not get the current location. Click the map instead.",
        );
      },
      { enableHighAccuracy: true, timeout: 10_000 },
    );
  }

  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium text-ink">Location on the map (optional)</legend>
      <div className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
        <Field label="Latitude" name="house-latitude" error={errors.latitude}>
          <input
            id="house-latitude"
            type="number"
            step="any"
            className={inputClass}
            value={latitude}
            onChange={(e) => onChange(e.target.value, longitude)}
          />
        </Field>
        <Field label="Longitude" name="house-longitude" error={errors.longitude}>
          <input
            id="house-longitude"
            type="number"
            step="any"
            className={inputClass}
            value={longitude}
            onChange={(e) => onChange(latitude, e.target.value)}
          />
        </Field>
        <div className="flex gap-2 pb-0.5">
          <Button variant="secondary" onClick={locateMe} disabled={locating}>
            {locating ? "Locating…" : "Use my current location"}
          </Button>
          {(latitude || longitude) && (
            <Button variant="ghost" onClick={() => onChange("", "")}>
              Clear
            </Button>
          )}
        </div>
      </div>
      {geoError && (
        <p role="alert" className="text-xs text-danger">
          {geoError}
        </p>
      )}
      <HouseMap
        label="Pick the house location"
        height={220}
        pins={pin ? [{ id: "picked", name: "House location", ...pin }] : []}
        onPick={(lat, lng) => onChange(String(lat), String(lng))}
      />
      <p className="text-xs text-muted">Click the map or drag the pin to set where the house is.</p>
    </fieldset>
  );
}
