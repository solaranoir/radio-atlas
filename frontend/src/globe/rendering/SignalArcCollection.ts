import * as THREE from "three";

import type { SignalPath } from "../types/signalPath";
import {
  TRANSITION_RATES_PER_SECOND,
} from "../utilities/transitionStandards";
import {
  createSignalArc,
  updateSignalArc,
} from "./createSignalArc";

type SignalArc = ReturnType<
  typeof createSignalArc
>;

export class SignalArcCollection {
  readonly group = new THREE.Group();

  private readonly arcs = new Map<
    string,
    SignalArc
  >();

  getArc(id: string): SignalArc | undefined {
    return this.arcs.get(id);
  }

  setPaths(paths: SignalPath[]): void {
    const incomingIds = new Set<string>();

    for (const path of paths) {
      incomingIds.add(path.id);
      const existingArc = this.arcs.get(path.id);

      if (existingArc !== undefined) {
        updateSignalArc(existingArc, path);
        continue;
      }

      const arc = createSignalArc(path);

      this.arcs.set(path.id, arc);
      this.group.add(arc);
    }

    for (const [id, arc] of this.arcs) {
      if (incomingIds.has(id)) {
        continue;
      }

      this.group.remove(arc);

      arc.geometry.dispose();
      arc.material.dispose();

      this.arcs.delete(id);
    }
  }
  update(
    deltaSeconds: number,
    reducedMotion = false,
  ): void {

    for (const arc of this.arcs.values()) {
      if (
        arc.userData.isSelected ===
        true
      ) {
        continue;
      }

      const targetOpacity =
        arc.userData.targetOpacity as
          | number
          | undefined;

      if (
        targetOpacity === undefined
      ) {
        continue;
      }

      if (reducedMotion) {
        arc.material.opacity =
          targetOpacity;

        continue;
      }

      const currentOpacity =
        arc.material.opacity;

      const difference =
        targetOpacity - currentOpacity;

      if (Math.abs(difference) < 0.001) {
        arc.material.opacity =
          targetOpacity;

        continue;
      }

      const maximumChange =
        TRANSITION_RATES_PER_SECOND
          .opacity *
        deltaSeconds;

      const change =
        Math.sign(difference) *
        Math.min(
          Math.abs(difference),
          maximumChange,
        );

      arc.material.opacity +=
        change;
    }
  }

  dispose(): void {
    for (const arc of this.arcs.values()) {
      arc.geometry.dispose();
      arc.material.dispose();
    }

    this.arcs.clear();
    this.group.clear();
  }
}
