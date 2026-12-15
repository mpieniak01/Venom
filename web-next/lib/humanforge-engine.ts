import {
  AmbientLight, Box3, BufferAttribute, DirectionalLight, Mesh, MeshStandardMaterial,
  PerspectiveCamera, Plane, Scene, Vector3, WebGLRenderer,
  type BufferGeometry,
} from "three";
import { GLTFExporter } from "three/addons/exporters/GLTFExporter.js";
import { DEFAULT_HUMAN, HumanAvatar, loadHumanPackage, type HumanConfig } from "humanforge/human";

const skins = ["young_caucasian_female", "young_asian_female", "young_african_female", "middleage_caucasian_male"] as const;
const eyes = ["brownlight", "blue", "green", "grey"] as const;
const hair = ["bob02", "short04", "rehmanpolanski_hair_bun_brown", ""] as const;
const faceChannels = ["jawOpen", "eyeBlinkLeft", "eyeBlinkRight"] as const;
const detail = [
  "headWidth", "faceFat", "jaw", "cheekBones", "eyeOpening", "eyeSpacing",
  "noseWidth", "noseLength", "mouthWidth", "upperLip", "lowerLip",
] as const;
type DetailKey = (typeof detail)[number];
type ParameterKey = DetailKey | "gender" | "age" | "skin" | "eyes" | "hair";
type Parameter = { key: ParameterKey; min: number; max: number; step: number; options?: readonly string[] };
export type HumanForgeParameters = Record<ParameterKey, number>;

export const humanForgeParameters: readonly Parameter[] = [
  { key: "gender", min: 0, max: 1, step: 0.01 },
  { key: "age", min: 0, max: 1, step: 0.01 },
  ...detail.map((key) => ({ key, min: -1, max: 1, step: 0.01 })),
  { key: "skin", min: 0, max: skins.length - 1, step: 1, options: ["fair", "olive", "dark", "bearded"] },
  { key: "eyes", min: 0, max: eyes.length - 1, step: 1, options: ["hazel", "blue", "green", "grey"] },
  { key: "hair", min: 0, max: hair.length - 1, step: 1, options: ["bob", "short", "bun", "none"] },
];

export const defaultHumanForgeParameters: HumanForgeParameters = {
  gender: 0.45, age: 0.3, headWidth: 0, faceFat: 0, jaw: 0, cheekBones: 0,
  eyeOpening: 0, eyeSpacing: 0, noseWidth: 0, noseLength: 0, mouthWidth: 0,
  upperLip: 0, lowerLip: 0, skin: 0, eyes: 0, hair: 0,
};

export type HumanForgePreview = {
  update(params: HumanForgeParameters): Promise<void>;
  setExpression(jawOpen: number, blink: number): void;
  exportGLB(name: string): Promise<File>;
  dispose(): void;
};

function config(params: HumanForgeParameters): HumanConfig {
  return {
    ...DEFAULT_HUMAN,
    gender: params.gender,
    age: params.age,
    skin: skins[params.skin] ?? skins[0],
    eyes: eyes[params.eyes] ?? eyes[0],
    hair: (hair[params.hair] ?? hair[0]) || null,
    clothes: [],
    detail: Object.fromEntries(detail.map((key) => [key, params[key]])),
  };
}

async function applyConfig(avatar: HumanAvatar, pkg: Awaited<ReturnType<typeof loadHumanPackage>>, params: HumanForgeParameters) {
  try {
    await avatar.setConfig(config(params));
  } catch (error) {
    // HumanForge 0.9 keeps rejected proxy promises. Evict only the failed entries.
    for (const [id, pending] of pkg.proxyCache) {
      void pending.catch(() => {
        if (pkg.proxyCache.get(id) === pending) pkg.proxyCache.delete(id);
      });
    }
    throw error;
  }
}

function headFrame(avatar: HumanAvatar) {
  avatar.group.updateMatrixWorld(true);
  const neck = avatar.bones.find((bone) => bone.name.endsWith(":Neck"));
  const head = avatar.bones.find((bone) => bone.name.endsWith(":Head"));
  if (!neck || !head) throw new Error("Brak kości szyi i głowy.");
  const neckPosition = neck.getWorldPosition(new Vector3());
  const headPosition = head.getWorldPosition(new Vector3());
  return { headPosition, minY: neckPosition.y + 0.34 * (headPosition.y - neckPosition.y) };
}

export async function createHumanForgePreview(canvas: HTMLCanvasElement): Promise<HumanForgePreview> {
  const pkg = await loadHumanPackage("/avatar-assets/humanforge-0.9.0", {
    async fetch(url) {
      const response = await fetch(url);
      if (!response.ok) throw new Error(`Nie można wczytać zasobu HumanForge (${response.status}).`);
      return response.arrayBuffer();
    },
  });
  const avatar = new HumanAvatar(pkg);
  avatar.textureSize = "1k";
  let renderer: WebGLRenderer;
  try {
    renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true });
  } catch (error) {
    avatar.dispose();
    throw error;
  }
  const scene = new Scene();
  const camera = new PerspectiveCamera(35, 1, 0.01, 20);
  const mainLight = new DirectionalLight(0xfff2e7, 2.4);
  mainLight.position.set(1, 2, 4);
  const fillLight = new DirectionalLight(0xc9dcff, 1);
  fillLight.position.set(-2, 1, 2);
  scene.add(avatar.group, new AmbientLight(0xffffff, 1), mainLight, fillLight);
  let frame = { headPosition: new Vector3(), minY: 0 };
  let params = defaultHumanForgeParameters;
  let disposed = false;
  let currentUpdate = Promise.resolve();
  let updateVersion = 0;
  let rendered = false;
  let extent = 0;
  let jaw = 0;
  let eyelids = 0;
  const clipPlane = new Plane(new Vector3(0, 1, 0), 0);
  renderer.clippingPlanes = [clipPlane];
  const applyExpression = () => {
    avatar.setExpression("jawOpen", jaw);
    avatar.setExpression("eyeBlinkLeft", eyelids);
    avatar.setExpression("eyeBlinkRight", eyelids);
  };
  const render = () => {
    if (disposed || !rendered) return;
    const width = Math.max(1, canvas.clientWidth);
    const height = Math.max(1, canvas.clientHeight);
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (renderer.getPixelRatio() !== ratio) renderer.setPixelRatio(ratio);
    if (canvas.width !== Math.floor(width * ratio) || canvas.height !== Math.floor(height * ratio)) {
      renderer.setSize(width, height, false);
    }
    camera.aspect = width / height;
    const center = frame.headPosition.clone();
    center.y = frame.minY + extent * 0.51;
    const distance = extent * 1.8 * Math.max(1, 0.72 / camera.aspect);
    camera.position.copy(center).add(new Vector3(distance * 0.08, 0, distance));
    camera.lookAt(center);
    camera.updateProjectionMatrix();
    renderer.render(scene, camera);
  };
  const observer = new ResizeObserver(render);
  observer.observe(canvas);
  const destroy = () => {
    if (disposed) return;
    disposed = true;
    observer.disconnect();
    renderer.dispose();
    void currentUpdate.catch(() => undefined).finally(() => {
      avatar.dispose();
      for (const texture of pkg.textureCache.values()) {
        void texture.then((value) => value.dispose(), () => undefined);
      }
    });
  };
  const update = (next: HumanForgeParameters) => {
    const version = ++updateVersion;
    const snapshot = { ...next };
    currentUpdate = currentUpdate.catch(() => undefined).then(async () => {
      if (disposed || version !== updateVersion) return;
      await applyConfig(avatar, pkg, snapshot);
      if (disposed) return;
      params = snapshot;
      frame = headFrame(avatar);
      // A precise, rest-pose box avoids stale SkinnedMesh bounds after reshaping.
      extent = Math.max(0.17, new Box3().setFromObject(avatar.group, true).max.y - frame.minY);
      clipPlane.constant = -frame.minY;
      applyExpression();
      rendered = true;
      render();
    });
    return currentUpdate;
  };

  try {
    await update(defaultHumanForgeParameters);
  } catch (error) {
    destroy();
    throw error;
  }
  return {
    update,
    setExpression(jawOpen, blink) {
      if (disposed) return;
      jaw = jawOpen;
      eyelids = blink;
      applyExpression();
      render();
    },
    async exportGLB(name) {
      await currentUpdate;
      if (disposed) throw new Error("Podgląd HumanForge został zamknięty.");
      return exportHead(pkg, params, name);
    },
    dispose: destroy,
  };
}

async function exportHead(pkg: Awaited<ReturnType<typeof loadHumanPackage>>, params: HumanForgeParameters, name: string) {
  const avatar = new HumanAvatar(pkg);
  avatar.textureSize = "1k";
  try {
    const appearance = config(params);
    await avatar.setConfig(appearance);
    const { minY } = headFrame(avatar);
    const meshes = new Map<BufferGeometry, boolean>();
    const indexes = faceChannels.map((channel) => avatar.expressionNames.indexOf(channel));
    if (indexes.some((index) => index < 0)) throw new Error("Brak kanałów ust lub powiek.");
    avatar.group.traverse((object) => {
      if (!(object instanceof Mesh) || !object.visible) return;
      if (object.userData.softPass) {
        object.visible = false;
        return;
      }
      const geometry: BufferGeometry = object.geometry;
      if (!meshes.has(geometry)) {
        const positions = geometry.morphAttributes.position;
        if (positions && indexes.every((index) => positions[index])) {
          geometry.morphAttributes.position = indexes.map((index) => positions[index]);
        }
        meshes.set(geometry, clipGeometry(geometry, minY));
      }
      object.visible = meshes.get(geometry) === true;
      if (object.visible && geometry.morphAttributes.position?.length === faceChannels.length) {
        object.morphTargetDictionary = Object.fromEntries(faceChannels.map((channel, index) => [channel, index]));
        object.morphTargetInfluences = faceChannels.map(() => 0);
      }
      if (object.name === `hair-${appearance.hair}` && object.material instanceof MeshStandardMaterial) {
        object.material.transparent = true;
        object.material.alphaToCoverage = false;
        object.material.alphaTest = 0;
        object.material.roughness = 0.77;
      }
    });
    const blob = await new GLTFExporter().parseAsync(avatar.group, { binary: true, onlyVisible: true, maxTextureSize: 1024 });
    if (!(blob instanceof ArrayBuffer)) throw new Error("Eksport HumanForge nie zwrócił pliku GLB.");
    return new File([blob], `${name}.glb`, { type: "model/gltf-binary" });
  } finally {
    avatar.dispose();
  }
}

type ClippedVertex = { a: number; b: number; t: number };

function clipTriangles(position: BufferAttribute, index: BufferAttribute | null, minY: number) {
  const vertices: ClippedVertex[] = [];
  const triangles: number[] = [];
  const vertexIndices = new Map<string, number>();
  const append = ({ a, b, t }: ClippedVertex) => {
    const key = a === b ? String(a) : `${Math.min(a, b)}:${Math.max(a, b)}`;
    const cached = vertexIndices.get(key);
    if (cached !== undefined) return cached;
    const next = vertices.length;
    vertices.push({ a, b, t });
    vertexIndices.set(key, next);
    return next;
  };

  const count = index?.count ?? position.count;
  for (let offset = 0; offset < count; offset += 3) {
    const source = [0, 1, 2].map((corner) => index?.getX(offset + corner) ?? offset + corner);
    const polygon: number[] = [];
    for (let corner = 0; corner < 3; corner++) {
      const a = source[(corner + 2) % 3];
      const b = source[corner];
      const ya = position.getY(a);
      const yb = position.getY(b);
      if ((ya < minY && yb > minY) || (yb < minY && ya > minY)) {
        polygon.push(append({ a, b, t: (minY - ya) / (yb - ya) }));
      }
      if (yb >= minY) polygon.push(append({ a: b, b, t: 0 }));
    }
    for (let corner = 1; corner + 1 < polygon.length; corner++) {
      triangles.push(polygon[0], polygon[corner], polygon[corner + 1]);
    }
  }

  return { vertices, triangles };
}

function clipGeometry(geometry: BufferGeometry, minY: number) {
  const position = geometry.getAttribute("position");
  if (!(position instanceof BufferAttribute)) throw new Error("Nieobsługiwany format geometrii HumanForge.");
  const { vertices, triangles } = clipTriangles(position, geometry.getIndex(), minY);
  if (!triangles.length) return false;
  const interpolate = (attribute: BufferAttribute, normalize = false) => {
    const TypedArray = attribute.array.constructor as new (length: number) => BufferAttribute["array"];
    const { itemSize } = attribute;
    const output = new BufferAttribute(new TypedArray(vertices.length * itemSize), itemSize, attribute.normalized);
    const normal = new Vector3();
    vertices.forEach(({ a, b, t }, next) => {
      for (let component = 0; component < itemSize; component++) {
        const first = attribute.array[a * itemSize + component];
        const last = attribute.array[b * itemSize + component];
        output.array[next * itemSize + component] = first + (last - first) * t;
      }
      if (normalize && a !== b) {
        normal.fromBufferAttribute(output, next).normalize();
        output.setXYZ(next, normal.x, normal.y, normal.z);
      }
    });
    return output;
  };

  const sourceSkinIndices = geometry.getAttribute("skinIndex");
  const sourceSkinWeights = geometry.getAttribute("skinWeight");
  for (const [name, attribute] of Object.entries(geometry.attributes)) {
    if (!(attribute instanceof BufferAttribute)) throw new Error("Nieobsługiwany format geometrii HumanForge.");
    geometry.setAttribute(name, interpolate(attribute, name === "normal"));
  }

  if (sourceSkinIndices && sourceSkinWeights) {
    const skinIndices = geometry.getAttribute("skinIndex");
    const skinWeights = geometry.getAttribute("skinWeight");
    vertices.forEach(({ a, b, t }, next) => {
      if (a === b) return;
      const weights = new Map<number, number>();
      for (const [vertex, scale] of [[a, 1 - t], [b, t]]) {
        for (let slot = 0; slot < 4; slot++) {
          const bone = sourceSkinIndices.getComponent(vertex, slot);
          const weight = sourceSkinWeights.getComponent(vertex, slot) * scale;
          weights.set(bone, (weights.get(bone) ?? 0) + weight);
        }
      }
      const strongest = [...weights].sort((first, second) => second[1] - first[1]).slice(0, 4);
      const total = strongest.reduce((sum, [, weight]) => sum + weight, 0) || 1;
      for (let slot = 0; slot < 4; slot++) {
        const [bone, weight] = strongest[slot] ?? [0, 0];
        skinIndices.setComponent(next, slot, bone);
        skinWeights.setComponent(next, slot, weight / total);
      }
    });
  }

  for (const name of ["position", "normal", "color"] as const) {
    const targets = geometry.morphAttributes[name];
    if (targets) geometry.morphAttributes[name] = targets.map((target) => {
      if (!(target instanceof BufferAttribute)) throw new Error("Nieobsługiwany format mimiki HumanForge.");
      return interpolate(target);
    });
  }
  geometry.setIndex(triangles);
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  return true;
}
