import {
  Mesh,
  MeshBasicMaterial,
  SphereGeometry,
} from "three";

import type { Station } from "../types/station";
import { geographicToGlobeCoordinates } from "../utilities/geographicCoordinates";
import { normalizeCoordinates } from "../utilities/normalizeCoordinates";
import { EARTH_RADIUS } from "./createEarth";

const STATION_MARKER_RADIUS = 0.018;
const STATION_SURFACE_OFFSET = 0.01;

export type StationMarkerMesh = Mesh<SphereGeometry, MeshBasicMaterial>;

export function createStationMarkerGeometry(): SphereGeometry {
  return new SphereGeometry(STATION_MARKER_RADIUS, 16, 16);
}

export function positionStationMarker(
  marker: StationMarkerMesh,
  station: Station,
): void {
  const coordinates = normalizeCoordinates({
    latitude: station.latitude,
    longitude: station.longitude,
  });

  const position = geographicToGlobeCoordinates(
    coordinates,
    EARTH_RADIUS + STATION_SURFACE_OFFSET,
  );

  marker.position.set(position.x, position.y, position.z);
  marker.userData.station = station;
}

export function createStationMarker(
  station: Station,
  sharedGeometry?: SphereGeometry,
): StationMarkerMesh {
  const geometry = sharedGeometry ?? createStationMarkerGeometry();

  const material = new MeshBasicMaterial({
    color: 0xff4d4d,
  });

  const marker = new Mesh(geometry, material);

  positionStationMarker(marker, station);

  return marker;
}
