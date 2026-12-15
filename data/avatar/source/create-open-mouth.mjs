import { mkdtemp, readFile, rename, rm, rmdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  Box3, BufferGeometry, Float32BufferAttribute, Group, Mesh, MeshStandardMaterial, Vector3,
} from "../../../web-next/node_modules/three/build/three.module.js";
import { FBXLoader } from "../../../web-next/node_modules/three/examples/jsm/loaders/FBXLoader.js";
import { GLTFExporter } from "../../../web-next/node_modules/three/examples/jsm/exporters/GLTFExporter.js";

globalThis.FileReader ??= class {
  async readAsArrayBuffer(blob) {
    this.result = await blob.arrayBuffer();
    this.onloadend();
  }
};

const assets = new URL("../../../web-next/public/avatar/", import.meta.url);
const original = await readFile(new URL("venom-tripo-p2.fbx", import.meta.url));
const source = new FBXLoader().parse(original.buffer.slice(original.byteOffset, original.byteOffset + original.byteLength), "");
source.updateMatrixWorld(true);
const bounds = new Box3().setFromObject(source, true);
const center = bounds.getCenter(new Vector3());
const scale = 2.2 / bounds.getSize(new Vector3()).y;
const sourceMesh = source.children.find((child) => child.isMesh);
const positions = sourceMesh.geometry.attributes.position;
const normals = sourceMesh.geometry.attributes.normal;

const blend = (low, high, value) => {
  const t = Math.max(0, Math.min(1, (value - low) / (high - low)));
  return t * t * (3 - 2 * t);
};
const gaussian = (value, width) => Math.exp(-((value / width) ** 2));
// Height of the lip crease at 0.07-unit intervals, measured from the frontal surface.
// Beyond |z| = 0.21 the lip seam rises slightly, above the deeper cheek fold.
const profile = [-0.502, -0.491, -0.490, -0.499, -0.496, -0.491];
function creaseGuide(z) {
  const distance = Math.min(Math.abs(z) / 0.07, profile.length - 1);
  const index = Math.floor(distance);
  return profile[index] + ((profile[index + 1] ?? profile[index]) - profile[index]) * (distance - index);
}
const expanded = Array.from({ length: positions.count }, (_, index) =>
  new Vector3().fromBufferAttribute(positions, index).applyMatrix4(sourceMesh.matrixWorld)
    .sub(center).multiplyScalar(scale));
const pointKey = (point) => point.toArray().map((value) => Math.round(value * 1e5)).join(",");
const points = new Map(expanded.map((point) => [pointKey(point), point]));
const triangles = Array.from({ length: expanded.length / 3 }, (_, index) =>
  expanded.slice(index * 3, index * 3 + 3).map(pointKey));
const edges = new Map();
for (const triangle of triangles) {
  for (let index = 0; index < 3; index++) {
    const a = triangle[index];
    const b = triangle[(index + 1) % 3];
    if (!edges.has(a)) edges.set(a, new Set());
    if (!edges.has(b)) edges.set(b, new Set());
    edges.get(a).add(b);
    edges.get(b).add(a);
  }
}

// Trace the groove through actual FBX edges. The guide only limits the search.
const depthGuide = [0.735, 0.729, 0.705, 0.665, 0.651];
function grooveDepth(z) {
  const interval = Math.min(4, Math.abs(z) / 0.07);
  const i = Math.floor(interval);
  return depthGuide[i] + ((depthGuide[i + 1] ?? depthGuide[i]) - depthGuide[i]) * (interval - i);
}
const lipNodes = [...points].filter(([, p]) => p.x > 0.58 && Math.abs(p.z) < 0.33
  && Math.abs(p.y - creaseGuide(p.z)) < 0.052
  && Math.abs(p.x - grooveDepth(p.z)) < 0.075).sort((a, b) => a[1].z - b[1].z);
function corner(z) {
  const target = new Vector3(grooveDepth(z), creaseGuide(z), z);
  return lipNodes.reduce((closest, candidate) =>
    candidate[1].distanceToSquared(target) < closest[1].distanceToSquared(target) ? candidate : closest);
}
const left = corner(-0.291);
const right = corner(0.285);
const distances = new Map([[left[0], 0]]);
const previous = new Map();
const lipKeys = new Set(lipNodes.map(([key]) => key));
for (const [key, point] of lipNodes) {
  if (!distances.has(key)) continue;
  for (const neighbor of edges.get(key)) {
    if (!lipKeys.has(neighbor)) continue;
    const next = points.get(neighbor);
    if (next.z <= point.z) continue;
    const dz = next.z - point.z;
    const dy = next.y - point.y - (creaseGuide(next.z) - creaseGuide(point.z));
    const cost = distances.get(key) + point.distanceTo(next)
      + 2.5 * Math.abs(dy) + dz * (30 * Math.abs(next.y - creaseGuide(next.z))
        + 38 * Math.abs(next.x - grooveDepth(next.z)));
    if (cost >= (distances.get(neighbor) ?? Infinity)) continue;
    distances.set(neighbor, cost);
    previous.set(neighbor, key);
  }
}
if (!previous.has(right[0])) throw new Error("No continuous FBX edge path between the mouth corners");
const cut = [right[0]];
while (cut.at(-1) !== left[0]) cut.push(previous.get(cut.at(-1)));
cut.reverse();
console.log(`Mouth crease: ${cut.length} original vertices, ${cut.length - 1} original edges`);
const cutVertices = new Set(cut);
const outline = cut.map((key) => points.get(key));
const incidentFaces = new Map(cut.map((key) => [key, []]));
triangles.forEach((face, index) => {
  for (const key of face) incidentFaces.get(key)?.push(index);
});
const lipFaces = new Map();
const nearbyLipVotes = new Map();
for (let index = 1; index < cut.length - 1; index++) {
  const key = cut[index];
  const before = cut[index - 1];
  const after = cut[index + 1];
  const sides = new Map();
  const neighbors = new Map();
  const queue = [];
  for (const faceIndex of incidentFaces.get(key)) {
    const face = triangles[faceIndex];
    const slot = face.indexOf(key);
    const next = face[(slot + 1) % 3];
    const prior = face[(slot + 2) % 3];
    const sign = next === before || prior === after ? 1 : next === after || prior === before ? -1 : 0;
    if (sign) {
      sides.set(faceIndex, sign);
      queue.push(faceIndex);
    }
    for (const radial of [next, prior]) {
      if (radial === before || radial === after) continue;
      if (!neighbors.has(radial)) neighbors.set(radial, []);
      neighbors.get(radial).push(faceIndex);
    }
  }
  // Walk each fan across the uncut radial edges to keep all adjacent triangles joined.
  for (const faceIndex of queue) {
    for (const radial of triangles[faceIndex]) {
      for (const neighbor of neighbors.get(radial) ?? []) {
        if (sides.has(neighbor)) {
          if (sides.get(neighbor) !== sides.get(faceIndex)) throw new Error("Non-manifold lip edge");
          continue;
        }
        sides.set(neighbor, sides.get(faceIndex));
        queue.push(neighbor);
      }
    }
  }
  if (sides.size !== incidentFaces.get(key).length) throw new Error("Incomplete lip vertex fan");
  lipFaces.set(key, sides);
  for (const [faceIndex, sign] of sides) {
    for (const neighbor of triangles[faceIndex]) {
      if (cutVertices.has(neighbor)) continue;
      nearbyLipVotes.set(neighbor, (nearbyLipVotes.get(neighbor) ?? 0) + sign);
    }
  }
}
function lipHeight(z) {
  const i = outline.findIndex((point) => point.z >= z);
  if (i === 0) return outline[0].y;
  if (i === -1) return outline.at(-1).y;
  const a = outline[i - 1];
  const b = outline[i];
  return a.y + (b.y - a.y) * (z - a.z) / (b.z - a.z);
}
// Propagate each fan's side over nearby mesh edges. The folds can cross the
// crease in projection, so height alone can assign a lower-lip vertex to the upper lip.
const lipSurface = new Map();
let surfaceRing = new Set();
for (const [key, votes] of nearbyLipVotes) {
  if (!votes) continue;
  const point = points.get(key);
  const distance = Math.min(...[...edges.get(key)].filter((neighbor) => cutVertices.has(neighbor))
    .map((neighbor) => point.distanceTo(points.get(neighbor))));
  lipSurface.set(key, { distance, sign: Math.sign(votes) });
  surfaceRing.add(key);
}
while (surfaceRing.size) {
  const nextRing = new Set();
  for (const key of surfaceRing) {
    const seed = lipSurface.get(key);
    for (const neighbor of edges.get(key)) {
      if (cutVertices.has(neighbor) || nearbyLipVotes.get(neighbor)) continue;
      const distance = seed.distance + points.get(key).distanceTo(points.get(neighbor));
      if (distance >= 0.18 || distance >= (lipSurface.get(neighbor)?.distance ?? Infinity)) continue;
      lipSurface.set(neighbor, { distance, sign: seed.sign });
      nextRing.add(neighbor);
    }
  }
  surfaceRing = nextRing;
}
const cornerRatio = (z) => Math.abs(z / (z < 0 ? left[1].z : right[1].z));
const mouthWidth = (z) => 1 - blend(0.46, 1, cornerRatio(z));
// A rounded opening tapers continuously from the center to the corners.
const openingWidth = (z) => (0.5 + 0.5 * Math.cos(Math.PI * Math.min(1, cornerRatio(z)))) ** 0.8;
// The lower rim follows the bow at rest but rounds off as it opens.
function lowerDrop(z) {
  const bow = (lipHeight(z) - lipHeight(0)) * (1 - blend(0.10, 0.21, Math.abs(z)));
  return 0.133 * openingWidth(z) + bow;
}

const skin = { positions: [], normals: [], jaw: [], blink: [] };
const interior = { positions: [], jaw: [] };
function skinVertex({ point, normal, height, side }, sign, distance) {
  const front = blend(0.43, 0.58, point.x);
  const width = mouthWidth(point.z) * front;
  const aperture = openingWidth(point.z) * front;
  const local = gaussian(side, sign > 0 ? 0.088 : 0.27);
  // Move the entire former resting gap into jawOpen. Zero is the original FBX.
  const rimLift = (sign > 0 ? 0.010 : -0.021) * width;
  const lowerFace = gaussian(point.z, 0.47) * front * gaussian(side, 0.49);
  const opening = sign > 0 ? 0.029 * aperture * local
    : -(lowerDrop(point.z) * front + 0.055 * lowerFace * blend(0.015, 0.15, -side)) * local;
  const eyelid = gaussian(Math.abs(point.z) - 0.35, 0.17) * gaussian(point.y - 0.17, 0.15) * front;
  const rolledSurface = distance > 0 ? (1 - blend(0.032, 0.1, distance)) * gaussian(side, 0.075) : 0;
  // Keep the folded surface behind the traced rim from crossing it in projection.
  const rimOpening = sign > 0 ? 0.029 * aperture : -lowerDrop(point.z) * front;
  const behindRim = sign * (height + rimLift * (local - 1) + opening - rimOpening);
  const openCorrection = -sign * Math.min(0, behindRim) * rolledSurface;
  skin.positions.push(point.x, point.y, point.z);
  skin.normals.push(normal.x, normal.y, normal.z);
  skin.jaw.push((sign < 0 ? -0.20 * Math.abs(opening) : 0) - (0.026 * width + 0.008 * aperture) * rolledSurface,
    rimLift * local + opening + openCorrection, 0);
  skin.blink.push(0, (0.16 - point.y) * 0.82 * eyelid, 0);
}

function innerVertex({ point }, row) {
  const front = blend(0.43, 0.58, point.x);
  const width = mouthWidth(point.z) * front;
  const aperture = openingWidth(point.z) * front;
  const top = row === 0;
  const bottom = row === 2;
  interior.positions.push(point.x, point.y, point.z);
  const drop = lowerDrop(point.z) * front;
  interior.jaw.push(bottom ? -0.20 * drop : row === 1 ? 0.01 * aperture + 0.005 * width : 0,
    (top ? 0.010 : bottom ? -0.021 : -0.006) * width + (bottom ? -drop : (top ? 0.029 : -0.052) * aperture), 0);
}

for (let index = 0; index < positions.count; index += 3) {
  const keys = triangles[index / 3];
  const triangle = [0, 1, 2].map((offset) => {
    const i = index + offset;
    return { point: expanded[i], normal: new Vector3().fromBufferAttribute(normals, i)
      .transformDirection(sourceMesh.matrixWorld) };
  });
  triangle.forEach((v, i) => {
    const onCut = cutVertices.has(keys[i]);
    const height = v.point.y - lipHeight(v.point.z);
    const surface = lipSurface.get(keys[i]);
    const sign = onCut ? (lipFaces.get(keys[i])?.get(index / 3) ?? 1)
      : (surface?.sign ?? Math.sign(height));
    const side = onCut ? 0 : Math.abs(height) * sign;
    skinVertex({ ...v, height, side }, sign, surface?.distance ?? Infinity);
  });
}
for (let i = 1; i < outline.length; i++) {
  const a = { point: outline[i - 1] };
  const b = { point: outline[i] };
  for (const row of [0, 1]) {
    for (const [v, r] of [[a, row], [b, row], [a, row + 1], [b, row], [b, row + 1], [a, row + 1]]) {
      innerVertex(v, r);
    }
  }
}

function buildMesh(data, name, color) {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new Float32BufferAttribute(data.positions, 3));
  if (data.normals) geometry.setAttribute("normal", new Float32BufferAttribute(data.normals, 3));
  else {
    // At rest all three lining rows coincide. Compute normals in the open pose.
    const open = new BufferGeometry();
    open.setAttribute("position", new Float32BufferAttribute(data.positions.map((p, i) => p + data.jaw[i]), 3));
    open.computeVertexNormals();
    geometry.setAttribute("normal", open.attributes.normal);
  }
  const jawOpen = new Float32BufferAttribute(data.jaw, 3);
  jawOpen.name = "jawOpen";
  geometry.morphTargetsRelative = true;
  geometry.morphAttributes.position = [jawOpen];
  if (data.blink) {
    const eyeBlink = new Float32BufferAttribute(data.blink, 3);
    eyeBlink.name = "eyeBlink";
    geometry.morphAttributes.position.push(eyeBlink);
  }
  const mesh = new Mesh(geometry, new MeshStandardMaterial({ color }));
  mesh.name = name;
  return mesh;
}

const model = new Group();
model.add(buildMesh(skin, "Tripo_P2_face", 0x879ba6),
  buildMesh(interior, "Tripo_P2_mouth_interior", 0x15141c));
const result = await new GLTFExporter().parseAsync(model, { binary: true });
const target = new URL("venom-tripo-p2-open-mouth.glb", assets);
const workDir = await mkdtemp(fileURLToPath(new URL(".tripo-build-", assets)));
const temporary = join(workDir, "model.glb");
try {
  await writeFile(temporary, Buffer.from(result));
  await rename(temporary, target);
} finally {
  await rm(temporary, { force: true });
  await rmdir(workDir);
}
