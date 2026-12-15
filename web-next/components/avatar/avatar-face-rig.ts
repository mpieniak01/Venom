import {
  BufferGeometry, Color, DoubleSide, Float32BufferAttribute, MathUtils, Matrix3, Mesh, MeshBasicMaterial,
  Vector3, type Matrix4,
} from "three";
import { avatarLipSeam, type AvatarFaceProfile } from "./avatar-face-fit";

const { smoothstep, lerp } = MathUtils;
const bell = (v: number) => Math.exp(-v * v);

// Two welded points in Mira's FBX inherit the lower lid normal on the eye.
// Split shading only on the eye side of the seam. The non-indexed triangles
// already have independent corners, so positions, UVs and blink stay intact.
function repairMiraEye(points: Vector3[], normals: number[], toPortrait: Matrix4) {
  const toFace = new Matrix3().getNormalMatrix(toPortrait);
  const toMesh = toFace.clone().invert();
  const direction = new Vector3();
  const seams = [
    { point: new Vector3(0.2316, 0.2660, 0.5723), normal: new Vector3(-0.20, -0.31, 0.93) },
    { point: new Vector3(0.2789, 0.2649, 0.5702), normal: new Vector3(0.18, -0.31, 0.93) },
  ];
  for (let i = 0; i < points.length; i++) {
    const p = points[i];
    if (p.y < 0.264 || p.y > 0.267) continue;
    const seam = seams.find(({ point }) => point.distanceToSquared(p) < 1e-8);
    if (!seam) continue;
    const start = i - i % 3;
    const eyeSide = [0, 1, 2].every(k => start + k === i ||
      direction.fromArray(normals, (start + k) * 3).applyNormalMatrix(toFace).y < 0);
    if (eyeSide) direction.copy(seam.normal).applyNormalMatrix(toMesh).toArray(normals, i * 3);
  }
}

function eyelidMotion({ x, y, z }: Vector3, face: AvatarFaceProfile) {
  const dx = Math.abs(x - face.center) - face.eyeX;
  const u = Math.abs(dx / face.halfWidth);
  const mid = face.eyeY + face.slope * dx - face.cornerDrop * smoothstep(u, 0, 1);
  const v = (y - mid) / face.height;
  const closure = mid - 0.26 * face.height * Math.max(0, 1 - u * u);
  const weight = (1 - smoothstep(u, 0.84, 1.36)) * (1 - smoothstep(Math.abs(v), 0.54, 1.62))
    * smoothstep(z, face.eyeZ - 0.155, face.eyeZ - 0.05);
  return (closure - y) * weight * 0.99;
}

// The original Tripo blink compresses the eyeball but leaves a visible gap.
// Align its lid edges to the same closure curve as the procedural rigs.
export function alignTripoBlink(mesh: Mesh, face: AvatarFaceProfile, toPortrait: Matrix4) {
  const index = mesh.morphTargetDictionary?.eyeBlink;
  const blink = index === undefined ? undefined : mesh.geometry.morphAttributes.position?.[index];
  if (!blink || !mesh.geometry.morphTargetsRelative) return;
  const up = new Vector3(0, 1, 0).applyMatrix3(new Matrix3().setFromMatrix4(toPortrait.clone().invert()));
  const point = new Vector3();
  for (let i = 0; i < blink.count; i++) {
    point.fromBufferAttribute(mesh.geometry.attributes.position, i).applyMatrix4(toPortrait);
    const dy = eyelidMotion(point, face);
    blink.setXYZ(i, up.x * dy, up.y * dy, up.z * dy);
  }
}

// In Tripo 2's 2.2-unit portrait space, leave the bow and central pad alone.
// Move each corner ~0.024 inward, fading out above the chin and into the cheeks.
function cornerShift(x: number, y: number, z: number) {
  const side = Math.abs(x);
  const lateral = smoothstep(side, 0.14, 0.32) * (1 - smoothstep(side, 0.32, 0.54));
  const front = smoothstep(z, 0.42, 0.60) * (1 - smoothstep(Math.abs(y), 0.055, 0.21));
  return -Math.sign(x) * 0.026 * lateral * front;
}

function padShift(x: number, y: number, z: number) {
  const side = Math.abs(x);
  // The rim vertices nearest the half-strength lip fade are at |x| ~0.222.
  // Stretch the pads a quarter of the remaining distance to each corner.
  // Stop at the last opening vertex to preserve both aperture and tip span.
  const pad = smoothstep(side, 0.14, 0.222) * (1 - smoothstep(side, 0.223, 0.2638))
    * (1 - smoothstep(Math.abs(y), 0.01, 0.11)) * smoothstep(z, 0.57, 0.63);
  const creaseLength = x < 0 ? 0.05119 : 0.05504;
  return Math.sign(x) * 0.25 * creaseLength * pad;
}

// Transform the authored smooth normals by the inverse transpose of the
// local deformation. Rebuilding normals on the split triangles gives facets.
function shiftNormal(n: Vector3, x: number, y: number, z: number) {
  const h = 0.0001;
  const dx = (cornerShift(x + h, y, z) - cornerShift(x - h, y, z)) / (2 * h);
  const dy = (cornerShift(x, y + h, z) - cornerShift(x, y - h, z)) / (2 * h);
  const dz = (cornerShift(x, y, z + h) - cornerShift(x, y, z - h)) / (2 * h);
  const nx = n.x / (1 + dx);
  return n.set(nx, n.y - nx * dy, n.z - nx * dz);
}

// Apply the same horizontal displacement to the skin and lining at rest.
// The relative jaw target keeps the original vertical travel and curvature.
export function softenTripoJaw(mesh: Mesh, face: AvatarFaceProfile, toPortrait: Matrix4) {
  const index = mesh.morphTargetDictionary?.jawOpen;
  const jaw = index === undefined ? undefined : mesh.geometry.morphAttributes.position?.[index];
  if (!jaw || !mesh.geometry.morphTargetsRelative) return;
  const { position, normal } = mesh.geometry.attributes;
  const point = new Vector3(), direction = new Vector3();
  const toFace = new Matrix3().getNormalMatrix(toPortrait);
  const toMesh = toFace.clone().invert();
  const horizontal = new Vector3(1, 0, 0).applyMatrix3(new Matrix3().setFromMatrix4(toPortrait.clone().invert()));
  for (let i = 0; i < jaw.count; i++) {
    point.fromBufferAttribute(position, i).applyMatrix4(toPortrait);
    const x = point.x - face.lipX, y = point.y - face.lipY;
    const pad = padShift(x, y, point.z);
    // Sample the taper midway through the stretch to soften the bend at
    // the outer lip while retaining the authored central jaw travel.
    const u = Math.abs(x + pad * 0.5) / face.halfMouth;
    const v = Math.abs(y) / face.halfMouth;
    const local = (1 - smoothstep(v, 0.1, 0.8)) * smoothstep(point.z, 0.42, 0.57);
    // The authored motion already tapers. A second steep smoothstep would
    // introduce a visible bend halfway between the centre and each corner.
    const taper = Math.max(0, 1 - (u / openingSpan[face.name]) ** 5);
    const scale = lerp(1, 0.87 * taper, local);
    jaw.setXYZ(i, scale * jaw.getX(i), scale * jaw.getY(i), scale * jaw.getZ(i));
    // Keep the smooth shading of the pad attached to its vertices. Applying
    // the short lateral stretch to the normals would pinch the cheeks.
    const shift = cornerShift(x, y, point.z) + pad;
    if (!shift) continue;
    direction.fromBufferAttribute(position, i).addScaledVector(horizontal, shift);
    position.setXYZ(i, direction.x, direction.y, direction.z);
    if (normal) {
      direction.fromBufferAttribute(normal, i).applyNormalMatrix(toFace);
      shiftNormal(direction, x, y, point.z).applyNormalMatrix(toMesh);
      normal.setXYZ(i, direction.x, direction.y, direction.z);
    }
  }
  mesh.geometry.boundingBox = null;
  mesh.geometry.boundingSphere = null;
}

// Fraction of each half-mouth that can separate. Leave the last stretch
// of the crease in contact even when the jaw is fully lowered.
const openingSpan = {
  "Tripo P2": 0.91, "Tripo OBJ": 0.86, Mira: 0.89, Vega: 0.88, Tutankhamun: 0.82,
} satisfies Record<AvatarFaceProfile["name"], number>;

// Shadow under the upper lip, a little reflected light on the lower rim.
// The GLB has a middle row as well. In both layouts the triangle pairs run
// from top to bottom and share the same positions as the skin.
export function shadeMouthLining(geometry: BufferGeometry, face: AvatarFaceProfile, toPortrait: Matrix4, rows: 2 | 3) {
  const positions = geometry.attributes.position;
  const colors = new Float32BufferAttribute(new Float32Array(3 * positions.count), 3);
  const point = new Vector3();
  const shadow = new Color(0x10090e), reflected = new Color(0x351b21), corner = new Color(0x452a29);
  const color = new Color();
  const levels = rows === 3 ? [0, 0, 0.16, 0, 0.16, 0.16, 0.16, 0.16, 1, 0.16, 1, 1] : [0, 0, 1, 0, 1, 1];
  for (let i = 0; i < positions.count; i++) {
    point.fromBufferAttribute(positions, i).applyMatrix4(toPortrait);
    const u = Math.abs(point.x - face.lipX) / face.halfMouth;
    color.lerpColors(shadow, reflected, levels[i % levels.length]).lerp(corner, smoothstep(u, 0.48, openingSpan[face.name]));
    colors.setXYZ(i, color.r, color.g, color.b);
  }
  geometry.setAttribute("color", colors);
}

function jawMotion(point: Vector3, distance: number, upper: boolean, face: AvatarFaceProfile) {
  const { x, y, z } = point;
  const w = face.halfMouth;
  const u = (x - face.lipX) / w;
  const v = distance / w;
  const radius = Math.abs(u) / openingSpan[face.name];
  const aperture = Math.max(0, 1 - radius * radius) ** 1.18;
  const chin = smoothstep(-v, 0, 0.65) * smoothstep(y, face.chinY - w, face.chinY);
  // The lower lip flattens as the jaw drops. Fade the Cupid's bow out of
  // its lower edge while retaining it on the upper lip.
  const flatten = (face.lipY - (y - distance)) * (1 - smoothstep(radius, 0.35, 0.95));
  const motion = upper ? w * 0.07 * aperture * bell(v / 0.36)
    : (-0.47 * w * aperture + flatten) * bell(v / 1.16) - w * 0.26 * bell(u / 1.5) * chin;
  return motion * smoothstep(z, 0.38, 0.54);
}

function target(values: number[], name: string) {
  const attribute = new Float32BufferAttribute(values, 3);
  attribute.name = name;
  return attribute;
}

function splitLipTriangle(
  triangle: readonly number[], distances: readonly number[], splitEdge: (a: number, b: number) => number,
  skin: number[], inside: number[],
) {
  const top: number[] = [];
  const bottom: number[] = [];
  const edge: number[] = [];
  for (const [index, a] of triangle.entries()) {
    const b = triangle[(index + 1) % triangle.length];
    const upper = distances[a] >= 0;
    (upper ? top : bottom).push(a);
    if (upper === (distances[b] >= 0)) continue;
    const rim = splitEdge(a, b);
    top.push(rim);
    bottom.push(rim + 1);
    edge.push(rim);
  }
  for (const side of [top, bottom]) {
    skin.push(side[0], side[1], side[2]);
    if (side.length === 4) skin.push(side[0], side[2], side[3]);
  }
  const [a, b] = edge;
  inside.push(a, b, b + 1, a, b + 1, a + 1);
}

// Vega already has a slit in the source mesh. No triangle crosses the seam
// there, so join the two nearest moving strips across each uncovered span.
function bridgeVegaLining(inside: number[], positions: number[], toPortrait: Matrix4) {
  const point = new Vector3();
  const rim = (index: number) => ({
    index, x: point.fromArray(positions, 3 * index).applyMatrix4(toPortrait).x,
  });
  const spans = [];
  for (let i = 0; i < inside.length; i += 6) {
    const a = rim(inside[i]);
    const b = rim(inside[i + 1]);
    spans.push(a.x < b.x ? { left: a, right: b } : { left: b, right: a });
  }
  spans.sort((a, b) => a.left.x - b.left.x);
  let end = spans[0].right;
  for (const { left, right } of spans) {
    if (left.x > end.x + 1e-5) {
      const a = end.index, b = left.index;
      inside.push(a, b, b + 1, a, b + 1, a + 1);
    }
    if (right.x > end.x) end = right;
  }
}

// Split just the triangles crossing the lips. Keep all original vertex IDs so
// previously saved surface anchors and the original texture remain usable.
export function rigAvatarFace(mesh: Mesh, face: AvatarFaceProfile, toPortrait: Matrix4) {
  const geometry = mesh.geometry;
  const { position, normal, uv } = geometry.attributes;
  if (geometry.index || geometry.groups.length || Object.keys(geometry.morphAttributes).length
    || !normal || !uv || Object.keys(geometry.attributes).length !== 3) return;
  const toLocal = new Matrix3().setFromMatrix4(toPortrait.clone().invert());
  const points: Vector3[] = [];
  const distances: number[] = [];
  const positions = Array.from(position.array);
  const normals = Array.from(normal.array);
  const uvs = Array.from(uv.array);
  const jaw: number[] = [];
  const blink: number[] = [];
  const delta = new Vector3();
  function addMotion(point: Vector3, distance: number, upper: boolean) {
    const dy = jawMotion(point, distance, upper, face);
    delta.set(0, dy, upper ? 0 : dy * 0.14).applyMatrix3(toLocal).toArray(jaw, jaw.length);
    delta.set(0, eyelidMotion(point, face), 0).applyMatrix3(toLocal).toArray(blink, blink.length);
  }
  for (let i = 0; i < position.count; i++) {
    const p = new Vector3().fromBufferAttribute(position, i).applyMatrix4(toPortrait);
    const d = p.y - avatarLipSeam(p.x, face);
    points.push(p);
    distances.push(d);
    addMotion(p, d, d >= 0);
  }

  if (face.name === "Mira") repairMiraEye(points, normals, toPortrait);
  const skin: number[] = [];
  const inside: number[] = [];
  function splitEdge(a: number, b: number) {
    const f = distances[a] / (distances[a] - distances[b]);
    const p = points[a].clone().lerp(points[b], f);
    const start = positions.length / 3;
    for (const [array, stride] of [[positions, 3], [normals, 3], [uvs, 2]] as const) {
      for (let j = 0; j < stride; j++) array.push(lerp(array[a * stride + j], array[b * stride + j], f));
      for (let j = 0; j < stride; j++) array.push(array[start * stride + j]);
    }
    addMotion(p, 0, true);
    addMotion(p, 0, false);
    return start;
  }

  for (let i = 0; i < position.count; i += 3) {
    const triangle = [i, i + 1, i + 2];
    if (!triangle.some(k => points[k].z > 0.38 && Math.abs(points[k].x - face.lipX) < face.halfMouth * 1.2)
      || triangle.every(k => (distances[k] >= 0) === (distances[i] >= 0))) {
      skin.push(...triangle);
      continue;
    }
    splitLipTriangle(triangle, distances, splitEdge, skin, inside);
  }
  if (!inside.length) return;
  if (face.name === "Vega") bridgeVegaLining(inside, positions, toPortrait);
  geometry.setAttribute("position", new Float32BufferAttribute(positions, 3));
  geometry.setAttribute("normal", new Float32BufferAttribute(normals, 3));
  geometry.setAttribute("uv", new Float32BufferAttribute(uvs, 2));
  geometry.setIndex(skin);
  geometry.morphTargetsRelative = true;
  geometry.morphAttributes.position = [target(jaw, "jawOpen"), target(blink, "eyeBlink")];
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  mesh.updateMorphTargets();

  // A dark strip shares both moving rims exactly, including at the corners.
  const lining = new BufferGeometry();
  const copyRim = (array: number[]) => inside.flatMap(i => array.slice(3 * i, 3 * i + 3));
  lining.setAttribute("position", new Float32BufferAttribute(copyRim(positions), 3));
  lining.morphTargetsRelative = true;
  lining.morphAttributes.position = [target(copyRim(jaw), "jawOpen")];
  shadeMouthLining(lining, face, toPortrait, 2);
  return new Mesh(lining, new MeshBasicMaterial({ color: 0x09070a, side: DoubleSide }));
}
