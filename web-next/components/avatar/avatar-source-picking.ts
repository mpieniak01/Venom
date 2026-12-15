import {
  Group, Mesh, MeshBasicMaterial, Quaternion, Raycaster, RingGeometry, Vector2, Vector3,
  type Camera, type Object3D,
} from "three";
import type { AvatarEffectSource } from "@/lib/avatar/effect-presets";
import { mouthInteriorMeshName } from "./avatar-model";

const dragThreshold = 5;

function coordinates(vector: Vector3): [number, number, number] {
  return [vector.x, vector.y, vector.z];
}

function isVisible(object: Object3D) {
  for (let ancestor: Object3D | null = object; ancestor; ancestor = ancestor.parent) {
    if (!ancestor.visible) return false;
  }
  return true;
}

export function createAvatarSourcePicking(
  canvas: HTMLCanvasElement,
  camera: Camera,
  turntable: Group,
  onPick: (source: AvatarEffectSource) => void,
) {
  const raycaster = new Raycaster();
  const pointer = new Vector2();
  const vertex = new Vector3();
  const surfacePoint = new Vector3();
  const cameraPosition = new Vector3();
  const viewDirection = new Vector3();
  const cameraRotation = new Quaternion();
  const parentRotation = new Quaternion();
  const defaultCursor = canvas.style.cursor;
  const marker = new Group();
  const outline = new Mesh(
    new RingGeometry(0.024, 0.045, 32),
    new MeshBasicMaterial({ color: "#071318", depthWrite: false, transparent: true, toneMapped: false }),
  );
  const ring = new Mesh(
    new RingGeometry(0.029, 0.040, 32),
    new MeshBasicMaterial({ color: "#84fff1", depthWrite: false, transparent: true, toneMapped: false }),
  );
  outline.renderOrder = 3;
  ring.renderOrder = 4;
  marker.add(outline, ring);
  marker.visible = false;
  turntable.add(marker);

  let model: Object3D | null = null;
  let enabled = false;
  let press: { id: number; x: number; y: number } | undefined;
  const targets: Mesh[] = [];
  const anchorMeshes: Mesh[] = [];

  function didMove(event: PointerEvent, origin: NonNullable<typeof press>) {
    return Math.hypot(event.clientX - origin.x, event.clientY - origin.y) > dragThreshold;
  }

  function onPointerDown(event: PointerEvent) {
    press = enabled && event.isPrimary && event.button === 0
      ? { id: event.pointerId, x: event.clientX, y: event.clientY } : undefined;
  }

  function onPointerMove(event: PointerEvent) {
    if (press?.id === event.pointerId && didMove(event, press)) press = undefined;
  }

  function onPointerCancel(event: PointerEvent) {
    if (press?.id === event.pointerId) press = undefined;
  }

  function onPointerUp(event: PointerEvent) {
    if (press?.id !== event.pointerId) return;
    const origin = press;
    press = undefined;
    if (!enabled || !model || event.button !== 0 || didMove(event, origin)) return;

    const bounds = canvas.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    pointer.set(
      2 * (event.clientX - bounds.left) / bounds.width - 1,
      1 - 2 * (event.clientY - bounds.top) / bounds.height,
    );
    if (Math.abs(pointer.x) > 1 || Math.abs(pointer.y) > 1) return;

    model.updateWorldMatrix(true, true);
    camera.updateWorldMatrix(true, false);
    raycaster.setFromCamera(pointer, camera);
    const hit = raycaster.intersectObjects(targets, false).find(({ object }) => isVisible(object));
    const object = hit?.object;
    if (!hit || !(object instanceof Mesh) || object.name === mouthInteriorMeshName) return;
    const { face, barycoord } = hit;
    if (!face || !barycoord || hit.instanceId !== undefined) {
      onPick({ point: coordinates(turntable.worldToLocal(hit.point)) });
      return;
    }

    // The effect uses the rest-space surface. The same triangle moves the marker with facial morphs.
    const triangle: [number, number, number] = [face.a, face.b, face.c];
    const barycentric = coordinates(barycoord);
    const positions = object.geometry.attributes.position;
    surfacePoint.set(0, 0, 0);
    triangle.forEach((index, i) => {
      surfacePoint.addScaledVector(vertex.fromBufferAttribute(positions, index), barycentric[i]);
    });
    surfacePoint.applyMatrix4(object.matrixWorld);
    onPick({
      point: coordinates(turntable.worldToLocal(surfacePoint)),
      meshIndex: anchorMeshes.indexOf(object),
      triangle,
      barycentric,
    });
  }

  canvas.addEventListener("pointerdown", onPointerDown);
  canvas.addEventListener("pointermove", onPointerMove);
  canvas.addEventListener("pointerup", onPointerUp);
  canvas.addEventListener("pointercancel", onPointerCancel);
  canvas.addEventListener("lostpointercapture", onPointerCancel);

  return {
    setModel(root: Object3D | null) {
      model = root;
      press = undefined;
      targets.length = 0;
      anchorMeshes.length = 0;
      model?.traverse((object) => {
        if (!(object instanceof Mesh) || !object.geometry.attributes.position) return;
        targets.push(object);
        if (object.name !== mouthInteriorMeshName) anchorMeshes.push(object);
      });
    },
    update(active: boolean, source: AvatarEffectSource | undefined) {
      if (enabled !== active) {
        canvas.style.cursor = active ? "crosshair" : defaultCursor;
        enabled = active;
      }
      if (!enabled) press = undefined;
      marker.visible = active && !!model && !!source;
      if (!marker.visible || !source) return;

      const { meshIndex, triangle, barycentric } = source;
      const mesh = meshIndex === undefined ? undefined : anchorMeshes[meshIndex];
      if (mesh && triangle && barycentric
        && triangle.every((i) => Number.isInteger(i) && i >= 0 && i < mesh.geometry.attributes.position.count)) {
        surfacePoint.set(0, 0, 0);
        triangle.forEach((index, i) => {
          surfacePoint.addScaledVector(mesh.getVertexPosition(index, vertex), barycentric[i]);
        });
        mesh.localToWorld(surfacePoint);
      } else {
        turntable.localToWorld(surfacePoint.fromArray(source.point));
      }

      camera.getWorldPosition(cameraPosition);
      viewDirection.subVectors(cameraPosition, surfacePoint).normalize();
      marker.position.copy(turntable.worldToLocal(surfacePoint.addScaledVector(viewDirection, 0.026)));
      camera.getWorldQuaternion(cameraRotation);
      turntable.getWorldQuaternion(parentRotation);
      marker.quaternion.copy(parentRotation.invert().multiply(cameraRotation));
    },
    dispose() {
      if (enabled) canvas.style.cursor = defaultCursor;
      canvas.removeEventListener("pointerdown", onPointerDown);
      canvas.removeEventListener("pointermove", onPointerMove);
      canvas.removeEventListener("pointerup", onPointerUp);
      canvas.removeEventListener("pointercancel", onPointerCancel);
      canvas.removeEventListener("lostpointercapture", onPointerCancel);
      turntable.remove(marker);
      outline.geometry.dispose();
      outline.material.dispose();
      ring.geometry.dispose();
      ring.material.dispose();
    },
  };
}
