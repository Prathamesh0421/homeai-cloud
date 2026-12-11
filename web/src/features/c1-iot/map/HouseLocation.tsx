/**
 * One house on the map, loaded from C1 with the user's own token (``GET /houses/{id}``).
 * Used inside other components' cards: C2 alert detail and C4 home overview.
 */

import { useQuery } from "@tanstack/react-query";
import { c1Keys, getHouse } from "../../../api/c1";
import { errorText } from "../format";
import { HouseMap } from "./HouseMap";
import { directionsUrl, formatCoords, hasPin, housePin } from "./pins";

export interface HouseLocationProps {
  houseId: string;
  /** Draw the pin in alert red (open alert at this house). */
  alert?: boolean;
  height?: number;
}

export function HouseLocation({ houseId, alert = false, height = 240 }: HouseLocationProps) {
  const house = useQuery({
    queryKey: c1Keys.house(houseId),
    queryFn: () => getHouse(houseId),
    enabled: houseId !== "",
    staleTime: 60_000,
  });

  if (!houseId) return <p className="text-sm text-muted">No house selected.</p>;
  if (house.isPending) {
    return <div aria-label="Loading location" className="animate-pulse rounded-lg bg-surface-2" style={{ height }} />;
  }
  if (house.isError) return <p className="text-sm text-muted">Location unavailable: {errorText(house.error)}</p>;

  const h = house.data;
  if (!hasPin(h)) {
    return (
      <p className="text-sm text-muted">
        No location set for {h.name} yet. IoT staff can pin it on the Houses page.
      </p>
    );
  }
  return (
    <div className="space-y-2">
      <HouseMap label={`Map showing ${h.name}`} pins={[housePin(h, alert ? "alert" : "default")]} height={height} />
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
        <span>
          {h.address ? `${h.address} · ` : ""}
          {formatCoords(h.latitude, h.longitude)}
        </span>
        <a
          href={directionsUrl(h.latitude, h.longitude)}
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-ink underline"
        >
          Get directions
        </a>
      </div>
    </div>
  );
}
