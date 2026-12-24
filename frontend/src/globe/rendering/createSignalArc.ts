import {
  BufferGeometry,
  Line,
  LineBasicMaterial,
  Vector3,
} from "three";

import type { SignalPath } from "../types/signalPath";
import { generateGreatCirclePath } from "../utilities/greatCirclePath";
import { mapPropagationIntensity } from "../utilities/propagationIntensity";
import { EARTH_RADIUS } from "./createEarth";

const DEFAULT_SEGMENTS = 64;
const DEFAULT_ARC_HEIGHT = 0.15;
const SURFACE_OFFSET = 0.005;

function hasSameEndpoints(
  first: SignalPath | undefined,
  second: SignalPath,
): boolean {
  if (!first) {
    return false;
  }

  return (
    first.source.latitude === second.source.latitude &&
    first.source.longitude === second.source.longitude &&
    first.target.latitude === second.target.latitude &&
    first.target.longitude === second.target.longitude
  );
}

export function createSignalArc(
  signalPath: SignalPath,
): Line<BufferGeometry, LineBasicMaterial> {
  const geometry = createSignalArcGeometry(signalPath);

  const intensity = mapPropagationIntensity(signalPath.strength);

  const material = new LineBasicMaterial({
    color: 0x66ccff,
    transparent: true,
    opacity: intensity.opacity,
  });

  const arc = new Line(geometry, material);

  arc.userData.signalPath = signalPath;
  arc.userData.targetOpacity = intensity.opacity;

  return arc;
}

export function createSignalArcGeometry(
  signalPath: SignalPath,
  segments = DEFAULT_SEGMENTS,
  arcHeight = DEFAULT_ARC_HEIGHT,
): BufferGeometry {
  const path = generateGreatCirclePath(signalPath.source, signalPath.target, {
    segments,
    radius: EARTH_RADIUS,
  });

  const points = path.map((point, index) => {
    const fraction = index / (path.length - 1);

    const elevation =
      SURFACE_OFFSET + arcHeight * Math.sin(Math.PI * fraction);

    const radius = EARTH_RADIUS + elevation;

    return new Vector3(point.x, point.y, point.z)
      .normalize()
      .multiplyScalar(radius);
  });

  return new BufferGeometry().setFromPoints(points);
}

export function updateSignalArc(
  arc: Line<BufferGeometry, LineBasicMaterial>,
  signalPath: SignalPath,
): void {
  const previousPath = arc.userData.signalPath as SignalPath | undefined;

  if (!hasSameEndpoints(previousPath, signalPath)) {
    const previousGeometry = arc.geometry;
    arc.geometry = createSignalArcGeometry(signalPath);
    previousGeometry.dispose();
  }

  const intensity = mapPropagationIntensity(signalPath.strength);

  arc.userData.signalPath = signalPath;
  arc.userData.targetOpacity = intensity.opacity;
}
