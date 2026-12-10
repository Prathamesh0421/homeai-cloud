/**
 * House map (OpenStreetMap tiles via Leaflet). Leaflet is loaded lazily, so pages without a map
 * do not download it. Other components (C2 alert detail, C4 home overview) use this through
 * ``HouseLocation``.
 */

import { lazy, Suspense } from "react";
import type { HouseMapProps } from "./pins";

const LeafletMap = lazy(() => import("./LeafletMap"));

export function HouseMap(props: HouseMapProps) {
  const height = props.height ?? 280;
  return (
    <Suspense
      fallback={<div aria-label="Loading map" className="animate-pulse rounded-lg bg-surface-2" style={{ height }} />}
    >
      <LeafletMap {...props} height={height} />
    </Suspense>
  );
}
