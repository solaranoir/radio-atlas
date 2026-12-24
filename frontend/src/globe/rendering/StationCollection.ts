import { Group, type SphereGeometry } from "three";

import type { Station } from "../types/station";
import {
    createStationMarker,
    createStationMarkerGeometry,
    positionStationMarker,
    type StationMarkerMesh,
} from "./createStationMarker";

export class StationCollection {
    readonly group = new Group();

    private readonly markers = new Map<string, StationMarkerMesh>();
    private readonly sharedGeometry: SphereGeometry =
        createStationMarkerGeometry();

    getMarker(id: string): StationMarkerMesh | undefined {
        return this.markers.get(id);
    }

    setStations(stations: Station[]): void {
        const incomingIds = new Set<string>();

        for (const station of stations) {
            incomingIds.add(station.id);

            const existingMarker = this.markers.get(station.id);

            if (existingMarker !== undefined) {
                this.updateMarker(existingMarker, station);
                continue;
            }

            const marker = createStationMarker(station, this.sharedGeometry);

            this.markers.set(station.id, marker);

            this.group.add(marker);
        }

        for (const [id, marker] of this.markers) {
            if (incomingIds.has(id)) {
                continue;
            }

            this.group.remove(marker);
            marker.material.dispose();
            this.markers.delete(id);
        }
    }

    dispose(): void {
        for (const marker of this.markers.values()) {
            marker.material.dispose();
        }

        this.sharedGeometry.dispose();
        this.markers.clear();
        this.group.clear();
    }

    private updateMarker(marker: StationMarkerMesh, station: Station): void {
        const previous = marker.userData.station as Station | undefined;

        if (
            previous !== undefined &&
            previous.latitude === station.latitude &&
            previous.longitude === station.longitude
        ) {
            marker.userData.station = station;
            return;
        }

        positionStationMarker(marker, station);
    }
}
