const DEG_TO_RAD = Math.PI / 180;

export interface GeographicCoordinates {
  latitude: number;
  longitude: number;
}

export interface GlobeCoordinates {
  x: number;
  y: number;
  z: number;
}

export function geographicToGlobeCoordinates(
  coordinates: GeographicCoordinates,
  radius = 1,
): GlobeCoordinates {
  const latitudeRadians = coordinates.latitude * DEG_TO_RAD;

  const longitudeRadians = coordinates.longitude * DEG_TO_RAD;

  const cosLatitude = Math.cos(latitudeRadians);

  return {
    x: radius * cosLatitude * Math.cos(longitudeRadians),
    y: radius * Math.sin(latitudeRadians),
    z: -radius * cosLatitude * Math.sin(longitudeRadians),
  };
}
