import { describe, expect, it } from "vitest";

import type { Station } from "../types/station";
import { StationCollection } from "./StationCollection";

const stationOne: Station = {
    id: "station-one",
    callsign: "KK7QEA",
    latitude: 36.1699,
    longitude: -115.1398,
};

const stationTwo: Station = {
    id: "station-two",
    callsign: "W1AW",
    latitude: 40.7128,
    longitude: -74.006,
};

describe("StationCollection", () => {
    it("adds multiple stations", () => {
        const collection = new StationCollection();

        collection.setStations([stationOne, stationTwo]);

        expect(collection.group.children).toHaveLength(2);

        collection.dispose();
    });

    it("updates an existing station without adding another marker", () => {
        const collection = new StationCollection();

        collection.setStations([stationOne]);

        const updatedStation: Station = {
            ...stationOne,
            callsign: "KK7QEA/P",
            latitude: 37.0,
            longitude: -116.0,
        };

        collection.setStations([updatedStation]);

        expect(collection.group.children).toHaveLength(1);

        expect(collection.group.children[0]?.userData.station).toEqual(
            updatedStation,
        );

        collection.dispose();
    });

    it("removes stations that are no longer present", () => {
        const collection = new StationCollection();

        collection.setStations([stationOne, stationTwo]);

        collection.setStations([stationTwo]);

        expect(collection.group.children).toHaveLength(1);

        expect(collection.group.children[0]?.userData.station).toEqual(
            stationTwo,
        );

        collection.dispose();
    });

    it("clears all rendered stations when disposed", () => {
        const collection = new StationCollection();

        collection.setStations([stationOne, stationTwo]);

        collection.dispose();

        expect(collection.group.children).toHaveLength(0);
    });

    it("shares one SphereGeometry across all markers and supports O(1) lookup", () => {
        const collection = new StationCollection();

        collection.setStations([stationOne, stationTwo]);

        const first = collection.getMarker(stationOne.id);
        const second = collection.getMarker(stationTwo.id);
        expect(first).toBeDefined();
        expect(second).toBeDefined();
        expect(first?.geometry).toBe(second?.geometry);

        const initialGeometry = first?.geometry;
        const initialMaterial = first?.material;
        collection.setStations([{ ...stationOne, callsign: "KK7QEA/M" }]);

        expect(collection.getMarker(stationOne.id)?.geometry).toBe(
            initialGeometry,
        );
        expect(collection.getMarker(stationOne.id)?.material).toBe(
            initialMaterial,
        );

        collection.dispose();
    });
});
