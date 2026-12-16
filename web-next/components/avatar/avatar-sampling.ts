import { InstancedMesh, Matrix3, Matrix4, Mesh, Vector3, type BufferGeometry, type Object3D } from "three";
import { MeshSurfaceSampler } from "three/addons/math/MeshSurfaceSampler.js";
import { mouthInteriorMeshName } from "./avatar-model";

type SurfaceGroup = {
  mesh: Mesh;
  linear?: Matrix3;
  weight: number;
  instances: { matrix: Matrix4; weight: number }[];
};

function uniformAreaScale(matrix: Matrix4) {
  const x = new Vector3(), y = new Vector3(), z = new Vector3();
  matrix.extractBasis(x, y, z);
  const xx = x.lengthSq(), yy = y.lengthSq(), zz = z.lengthSq();
  const tolerance = 1e-6 * Math.max(xx, yy, zz);
  const distortion = Math.max(Math.abs(xx - yy), Math.abs(xx - zz),
    Math.abs(x.dot(y)), Math.abs(x.dot(z)), Math.abs(y.dot(z)));
  return distortion <= tolerance ? xx : undefined;
}

function* instanceTransforms(mesh: Mesh, matrix: Matrix4) {
  if (!(mesh instanceof InstancedMesh)) {
    yield matrix;
    return;
  }
  const local = new Matrix4();
  for (let index = 0; index < mesh.count; index++) {
    mesh.getMatrixAt(index, local);
    yield matrix.clone().multiply(local);
  }
}

function addSurface(groups: Map<string, SurfaceGroup>, mesh: Mesh, matrix: Matrix4) {
  const scale = uniformAreaScale(matrix);
  const linear = scale === undefined ? new Matrix3().setFromMatrix4(matrix) : undefined;
  // Translation does not affect area. Uniform scale and rotation share the untransformed distribution.
  const key = linear?.elements.join(",") ?? "uniform";
  let group = groups.get(key);
  if (!group) {
    group = { mesh, linear, weight: 0, instances: [] };
    groups.set(key, group);
  }
  const weight = scale ?? 1;
  group.instances.push({ matrix, weight });
  group.weight += weight;
}

function* collectSurfaces(root: Object3D, yieldFrame: () => boolean) {
  root.updateWorldMatrix(true, true);
  const inverse = root.parent ? root.parent.matrixWorld.clone().invert() : new Matrix4();
  const meshes: { mesh: Mesh; matrix: Matrix4 }[] = [];
  root.traverseVisible((object) => {
    if (object instanceof Mesh && object.name !== mouthInteriorMeshName && object.geometry.attributes.position) {
      meshes.push({ mesh: object, matrix: new Matrix4().multiplyMatrices(inverse, object.matrixWorld) });
    }
  });
  const geometries = new Map<BufferGeometry, Map<string, SurfaceGroup>>();
  for (const { mesh, matrix } of meshes) {
    const groups = geometries.get(mesh.geometry) ?? new Map<string, SurfaceGroup>();
    geometries.set(mesh.geometry, groups);
    for (const transform of instanceTransforms(mesh, matrix)) {
      addSurface(groups, mesh, transform);
      if (yieldFrame()) yield;
    }
  }
  return geometries;
}

function* buildSampler({ mesh, linear }: SurfaceGroup, yieldFrame: () => boolean) {
  const { index, attributes: { position } } = mesh.geometry;
  const weights = new Float32Array(Math.floor((index?.count ?? position.count) / 3));
  const vertexIndex = index ? (offset: number) => index.getX(offset) : (offset: number) => offset;
  const origin = new Vector3(), edgeA = new Vector3(), edgeB = new Vector3();
  let area = 0;
  for (let face = 0; face < weights.length; face++) {
    const offset = face * 3;
    origin.fromBufferAttribute(position, vertexIndex(offset));
    edgeA.fromBufferAttribute(position, vertexIndex(offset + 1)).sub(origin);
    edgeB.fromBufferAttribute(position, vertexIndex(offset + 2)).sub(origin);
    if (linear) {
      edgeA.applyMatrix3(linear);
      edgeB.applyMatrix3(linear);
    }
    area += edgeA.cross(edgeB).length() / 2;
    weights[face] = area;
    if (yieldFrame()) yield;
  }
  // Keep the vertex data in local coordinates and give Three the weighted face distribution.
  const sampler = new MeshSurfaceSampler(mesh);
  sampler.distribution = weights;
  return { sampler, area };
}

function* measureSurfaces(geometries: Map<BufferGeometry, Map<string, SurfaceGroup>>, yieldFrame: () => boolean) {
  const surfaces: { group: SurfaceGroup; area: number }[] = [];
  let total = 0;
  for (const groups of geometries.values()) {
    for (const group of groups.values()) {
      const { area } = yield* buildSampler(group, yieldFrame);
      const weighted = area * group.weight;
      if (Number.isFinite(weighted) && weighted > 0) {
        total += weighted;
        surfaces.push({ group, area });
      }
    }
  }
  return { surfaces, total };
}

function* writeSamples(
  { group, area }: { group: SurfaceGroup; area: number },
  { points, vertex, scale }: { points: Float32Array; vertex: Vector3; scale: number },
  sampled: number, covered: number, yieldFrame: () => boolean,
) {
  // Only the active group holds a distribution during sampling, even with many distinct transforms.
  const { sampler } = yield* buildSampler(group, yieldFrame);
  for (const { matrix, weight } of group.instances) {
    covered += area * weight;
    const limit = Math.round(scale * covered);
    for (; sampled < limit; sampled++) {
      sampler.sample(vertex);
      vertex.applyMatrix4(matrix).toArray(points, sampled * 3);
      if (yieldFrame()) yield;
    }
    if (yieldFrame()) yield;
  }
  return sampled;
}

export const fullSurfaceSamples = 18000;

// Suspend between frames for large meshes while preserving the weighted distribution.
export function* sampleAvatarSurface(root: Object3D, compact = false): Generator<void, Float32Array> {
  let work = 0;
  const yieldFrame = () => {
    work += 1;
    return work % 4096 === 0;
  };
  const geometries = yield* collectSurfaces(root, yieldFrame);
  const { surfaces, total } = yield* measureSurfaces(geometries, yieldFrame);
  if (!total) return new Float32Array();
  const count = compact ? 12000 : fullSurfaceSamples;
  const points = new Float32Array(count * 3);
  const output = { points, vertex: new Vector3(), scale: count / total };
  let sampled = 0, covered = 0;
  for (const surface of surfaces) {
    const end = covered + surface.area * surface.group.weight;
    if (sampled < Math.round(output.scale * end)) {
      sampled = yield* writeSamples(surface, output, sampled, covered, yieldFrame);
    }
    covered = end;
  }
  return points;
}
