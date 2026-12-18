import {
  Box3, Float32BufferAttribute, FrontSide, InstancedMesh, Line, LoadingManager, Matrix4, Mesh, MeshBasicMaterial, MeshPhongMaterial,
  MeshStandardMaterial, Points, Quaternion, TextureLoader, Vector3,
} from "three";
import type { BufferGeometry, Material, Object3D, Texture } from "three";
import type { AvatarFaceRegion } from "@/lib/avatar/model-library";
import type { AvatarFaceSupport, AvatarFront } from "./avatar-state";
import { avatarFaceProfile, fitAvatarFace, namedAvatarFaceRegion, setAvatarFaceRegionCoordinates } from "./avatar-face-fit";
import { alignTripoBlink, rigAvatarFace, shadeMouthLining, softenTripoJaw } from "./avatar-face-rig";

export const mouthInteriorMeshName = "Tripo_P2_mouth_interior";
export const avatarFrontAngles: Record<AvatarFront, number> = {
  "+Z": 0, "+X": -Math.PI / 2, "−Z": Math.PI, "−X": Math.PI / 2,
};

type AvatarMorph = { weights: number[]; index: number; channel: "jaw" | "blink" };
export type AvatarModelSource = File | string;
type FaceRegionMapping = AvatarFaceRegion | "projected";
type FaceMaterial = (material: Material, mapping: FaceRegionMapping) => Material;

function nativeFaceRegion(mesh: Mesh, material: Material) {
  if (!(material instanceof MeshStandardMaterial || material instanceof MeshPhongMaterial
    || material instanceof MeshBasicMaterial)) return undefined;
  return namedAvatarFaceRegion(material.name) ?? namedAvatarFaceRegion(mesh.name);
}

function facialMorphs(mesh: Mesh): AvatarMorph[] {
  const weights = mesh.morphTargetInfluences;
  if (!weights || !mesh.morphTargetDictionary) return [];
  return Object.entries(mesh.morphTargetDictionary).flatMap<AvatarMorph>(([name, index]) => {
    const normalized = name.toLowerCase().replaceAll(/[^a-z]/g, "");
    if (/(?:jaw|mouth)open$/.test(normalized)) return [{ weights, index, channel: "jaw" }];
    if (/blink(?:left|right|l|r)?$/.test(normalized)) return [{ weights, index, channel: "blink" }];
    return [];
  });
}

export function disposeAvatarModel(root: Object3D) {
  const geometries = new Set<BufferGeometry>();
  const materials = new Set<Material>();
  const textures = new Set<Texture>();
  root.traverse((object) => {
    if (object instanceof InstancedMesh) object.dispose();
    if (!hasModelGeometry(object)) return;
    geometries.add(object.geometry);
    for (const material of [object.material].flat()) materials.add(material);
  });
  for (const geometry of geometries) geometry.dispose();
  for (const material of materials) {
    for (const value of Object.values(material)) {
      if (value?.isTexture) textures.add(value);
    }
    material.dispose();
  }
  for (const texture of textures) texture.dispose();
}

function hasModelGeometry(object: Object3D): object is Mesh | Line | Points {
  return object instanceof Mesh || object instanceof Line || object instanceof Points;
}

// Three loads the embedded Tripo textures but ignores the FBX reflection and shininess slots.
class EmbeddedTextures extends TextureLoader {
  readonly maps: Texture[] = [];

  override load(...args: Parameters<TextureLoader["load"]>) {
    const texture = super.load(...args);
    this.maps.push(texture);
    return texture;
  }
}

export function restoreTripoMaps(root: Object3D, textures: Texture[]) {
  const maps = new Map(textures.map((texture) => [texture.name, texture]));
  const roughnessMap = maps.get("roughness_texture");
  const metalnessMap = maps.get("metallic_texture");
  const map = maps.get("base_color_texture");
  if (!map || !roughnessMap || !metalnessMap || maps.size !== textures.length) return;
  const replacements = new Map<MeshPhongMaterial, MeshStandardMaterial>();
  const replace = (original: Material) => {
    if (!(original instanceof MeshPhongMaterial) || original.map !== map) return original;
    let material = replacements.get(original);
    if (!material) {
      material = new MeshStandardMaterial({
        map, normalMap: original.normalMap, roughnessMap, metalnessMap, metalness: 1, roughness: 1,
        side: original.side, name: original.name,
      });
      replacements.set(original, material);
      original.dispose();
    }
    return material;
  };
  root.traverse((object) => {
    if (!(object instanceof Mesh)) return;
    object.material = Array.isArray(object.material) ? object.material.map(replace) : replace(object.material);
  });
}

function parseEmbeddedFbx(parse: () => Object3D, requested: Set<string>) {
  const created = new Set<string>();
  const createUrl = URL.createObjectURL;
  // FBXLoader allocates URLs synchronously, including Video records no Texture references.
  URL.createObjectURL = (blob) => {
    const url = createUrl.call(URL, blob);
    created.add(url);
    return url;
  };
  try {
    return parse();
  } finally {
    URL.createObjectURL = createUrl;
    for (const url of created) {
      if (!requested.has(url)) URL.revokeObjectURL(url);
    }
  }
}

export async function loadAvatarModel(source: AvatarModelSource, signal: AbortSignal) {
  const name = typeof source === "string" ? source : source.name;
  const bytes = typeof source === "string"
    ? await fetch(source, { signal }).then((response) => {
      if (!response.ok) throw new Error(`Model download failed (${response.status})`);
      return response.arrayBuffer();
    }) : await source.arrayBuffer();
  signal.throwIfAborted();
  const manager = new LoadingManager();
  const urls = new Set<string>();
  manager.setURLModifier((url) => {
    if (url.startsWith("blob:")) urls.add(url);
    // Local imports must be self-contained.
    return /^(data|blob):/i.test(url) ? url : "data:,";
  });
  manager.onLoad = () => {
    urls.forEach((url) => URL.revokeObjectURL(url));
    urls.clear();
  };
  if (/\.fbx$/i.test(name)) {
    const { FBXLoader } = await import("three/addons/loaders/FBXLoader.js");
    signal.throwIfAborted();
    const textures = new EmbeddedTextures(manager);
    manager.addHandler(/^\.(png|jpe?g|webp)$/i, textures);
    const root = parseEmbeddedFbx(() => new FBXLoader(manager).parse(bytes, ""), urls);
    restoreTripoMaps(root, textures.maps);
    return root;
  }
  if (/\.obj$/i.test(name)) {
    const { OBJLoader } = await import("three/addons/loaders/OBJLoader.js");
    return new OBJLoader(manager).parse(new TextDecoder().decode(bytes));
  }
  const { GLTFLoader } = await import("three/addons/loaders/GLTFLoader.js");
  return (await new GLTFLoader(manager).parseAsync(bytes, "")).scene;
}

function addProjectedUv(
  root: Object3D, center: Vector3, size: Vector3, front: AvatarFront, flipY: boolean,
) {
  const uses = new Map<BufferGeometry, number>();
  root.traverse((object) => {
    if (hasModelGeometry(object) && !object.geometry.attributes.uv) {
      uses.set(object.geometry, (uses.get(object.geometry) ?? 0) + 1);
    }
  });
  const point = new Vector3();
  const rotation = new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), avatarFrontAngles[front]);
  const width = Math.max(0.001, front.endsWith("X") ? size.z : size.x);
  const height = Math.max(0.001, size.y);
  root.traverse((object) => {
    if (!(object instanceof Mesh) || !object.geometry.attributes.position
      || object.geometry.attributes.uv || object.name === mouthInteriorMeshName) return;
    const geometry = object.geometry;
    const usesLeft = uses.get(geometry) ?? 1;
    if (usesLeft > 1) {
      object.geometry = geometry.clone();
      uses.set(geometry, usesLeft - 1);
    }
    const positions = object.geometry.attributes.position;
    const uv = new Float32BufferAttribute(new Float32Array(2 * positions.count), 2);
    for (let i = 0; i < positions.count; i++) {
      point.fromBufferAttribute(positions, i).applyMatrix4(object.matrixWorld).sub(center).applyQuaternion(rotation);
      uv.setXY(i, 0.5 + point.x / width, 0.5 + (flipY ? 1 : -1) * point.y / height);
    }
    object.geometry.setAttribute("uv", uv);
  });
}

// Imported bounds can assume that morph weights sum to one. A full blink
// drives both eyelids together, so also include the fully closed pose.
function includeClosedEyes(mesh: Mesh, bindings: AvatarMorph[]) {
  const lids = bindings.filter(binding => binding.channel === "blink");
  if (lids.length < 2) return;
  const geometry = mesh.geometry;
  if (!geometry.boundingBox) geometry.computeBoundingBox();
  const bounds = geometry.boundingBox;
  if (!bounds) return;
  const previous = lids.map(({ weights, index }) => weights[index]);
  const vertex = new Vector3();
  try {
    for (const { weights, index } of lids) weights[index] = 1;
    for (let i = 0; i < geometry.attributes.position.count; i++) {
      bounds.expandByPoint(mesh.getVertexPosition(i, vertex));
    }
  } finally {
    lids.forEach(({ weights, index }, i) => { weights[index] = previous[i]; });
  }
}

function collectFaceBindings(
  originals: ReadonlyMap<Mesh, Material | Material[]>,
  nativeUv: ReadonlySet<Mesh>,
  faceMesh: Mesh | undefined,
  faceSupport: AvatarFaceSupport,
) {
  const morphs: AvatarMorph[] = [];
  const nativeRegions = new Map<Mesh, Map<Material, AvatarFaceRegion>>();
  for (const [mesh, original] of originals) {
    const bindings = facialMorphs(mesh);
    includeClosedEyes(mesh, bindings);
    morphs.push(...bindings);
    if (mesh === faceMesh || !nativeUv.has(mesh) || mesh.name === mouthInteriorMeshName) continue;
    const matches = new Map<Material, AvatarFaceRegion>();
    for (const material of [original].flat()) {
      const region = nativeFaceRegion(mesh, material);
      if (!region) continue;
      matches.set(material, region);
      faceSupport[region] = true;
    }
    if (matches.size) nativeRegions.set(mesh, matches);
  }
  return { morphs, nativeRegions };
}

function findTripoRig(meshes: Iterable<Mesh>) {
  const candidates = Array.from(meshes);
  if (candidates.length !== 2) return;
  const face = candidates.find(({ name }) => name === "Tripo_P2_face");
  const lining = candidates.find(({ name }) => name === mouthInteriorMeshName);
  if (face && lining && face.morphTargetDictionary?.eyeBlink !== undefined) return { face, lining };
}

function prepareFaceRig(
  originals: Map<Mesh, Material | Material[]>, center: Vector3, size: Vector3, scale: number, vertices: number,
) {
  const tripoRig = findTripoRig(originals.keys());
  const profile = avatarFaceProfile(size, tripoRig?.face.geometry.attributes.position.count ?? vertices);
  const faceMesh = tripoRig?.face ?? (originals.size === 1 ? originals.keys().next().value : undefined);
  if (!faceMesh || !profile) return {};
  const toPortrait = new Matrix4().makeRotationY(avatarFrontAngles[profile.front])
    .multiply(new Matrix4().makeScale(scale, scale, scale))
    .multiply(new Matrix4().makeTranslation(-center.x, -center.y, -center.z));
  const faceToPortrait = toPortrait.clone().multiply(faceMesh.matrixWorld);
  if (tripoRig) {
    alignTripoBlink(faceMesh, profile, faceToPortrait);
    // Bind pigment and lining colours to the original vertices before
    // moving the corners, so the texture follows the sculpted lip border.
    const regionFit = setAvatarFaceRegionCoordinates(faceMesh, profile, faceToPortrait);
    const liningToPortrait = toPortrait.multiply(tripoRig.lining.matrixWorld);
    shadeMouthLining(tripoRig.lining.geometry, profile, liningToPortrait, 3);
    softenTripoJaw(faceMesh, profile, faceToPortrait);
    softenTripoJaw(tripoRig.lining, profile, liningToPortrait);
    return { faceMesh, regionFit };
  }

  const lining = rigAvatarFace(faceMesh, profile, faceToPortrait);
  if (lining) {
    lining.name = mouthInteriorMeshName;
    faceMesh.add(lining);
    originals.set(lining, lining.material);
  }
  return { faceMesh, regionFit: setAvatarFaceRegionCoordinates(faceMesh, profile, faceToPortrait) };
}

// A cached overlay resolves one depth layer. Keep native cutouts, glass and
// two-sided surfaces on the live path where the actual depth buffer is shared.
function originalSweepReady(materials: Set<Material>) {
  const pending = new Set<Texture>();
  for (const material of materials) {
    if (material.transparent || material.alphaTest || !material.depthWrite || material.side !== FrontSide
      || ("transmission" in material && material.transmission)) return () => false;
    // FBX can finish parsing before embedded images have decoded.
    for (const value of Object.values(material)) {
      if (value?.isTexture && !value.image) pending.add(value);
    }
  }
  return () => {
    if (!pending.size) return true;
    for (const texture of pending) if (texture.image) pending.delete(texture);
    return pending.size === 0;
  };
}

export function prepareAvatarModel(root: Object3D, front: AvatarFront = "+Z", flipY = true) {
  root.updateMatrixWorld(true);
  const box = new Box3().setFromObject(root, true);
  const center = box.getCenter(new Vector3());
  const size = box.getSize(new Vector3());
  const scale = 2.2 / Math.max(size.x, size.y, size.z);
  if (!Number.isFinite(scale) || scale <= 0) throw new Error("Invalid model bounds");
  const originals = new Map<Mesh, Material | Material[]>();
  const nativeUv = new Set<Mesh>();
  let meshOnly = true;
  const nativeMaterials = new Set<Material>();
  let vertices = 0;
  root.traverse((object) => {
    if (object instanceof Line || object instanceof Points) meshOnly = false;
    if (!(object instanceof Mesh) || !object.geometry.attributes.position) return;
    vertices += object.geometry.attributes.position.count;
    originals.set(object, object.material);
    if (object.name !== mouthInteriorMeshName) {
      for (const material of [object.material].flat()) nativeMaterials.add(material);
    }
    if (object.geometry.attributes.uv) nativeUv.add(object);
  });
  if (!originals.size) throw new Error("Missing model geometry");
  // Procedural models without UVs get a front projection for the skin only.
  addProjectedUv(root, center, size, front, flipY);
  const { faceMesh, regionFit } = prepareFaceRig(originals, center, size, scale, vertices);
  const faceSupport: AvatarFaceSupport = { iris: !!faceMesh, lips: !!faceMesh, sclera: !!faceMesh };
  const { morphs, nativeRegions } = collectFaceBindings(originals, nativeUv, faceMesh, faceSupport);
  function applyMaterial(override?: Material, mouth?: Material, decorate?: FaceMaterial) {
    for (const [mesh, original] of originals) {
      const base = (mesh.name === mouthInteriorMeshName ? mouth : override) ?? original;
      const matches = nativeRegions.get(mesh);
      if (decorate && matches) {
        const apply = (material: Material) => {
          const region = matches.get(material);
          return region ? decorate(override ?? material, region) : override ?? material;
        };
        mesh.material = Array.isArray(original) ? original.map(apply) : apply(original);
      } else if (decorate && mesh === faceMesh) {
        mesh.material = Array.isArray(base) ? base.map((material) => decorate(material, "projected"))
          : decorate(base, "projected");
      } else {
        mesh.material = base;
      }
    }
  }
  root.scale.multiplyScalar(scale);
  root.position.multiplyScalar(scale).addScaledVector(center, -scale);
  return {
    root, morphs, applyMaterial, faceSupport, regionFit, faceFit: fitAvatarFace(size, vertices),
    meshOnly, originalSweepReady: originalSweepReady(nativeMaterials),
  };
}
