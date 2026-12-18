import {
  Box3, DepthTexture, HalfFloatType, InstancedMesh, Matrix4, Mesh, NearestFilter, PlaneGeometry, ShaderMaterial,
  SkinnedMesh, Vector3, Vector4, WebGLRenderTarget, type Color, type MeshBasicMaterial, type Object3D,
  type PerspectiveCamera, type Scene, type WebGLRenderer,
} from "three";
import type { AvatarDisplay } from "./avatar-state";
import { sameSweepBase } from "./studio-sweep";
import { cyberLighting } from "./cyber-surface";
import { latticeLighting } from "./lattice-surface";

type Uniforms = {
  uCachePass: { value: number };
  uSweepTime: { value: number };
  uGlow: { value: number };
  uGradation: { value: number };
  uActivity: { value: number };
  uCustomTint: { value: boolean };
  uTint: { value: Color };
};

export function canCachePortrait(display: AvatarDisplay, meshOnly: boolean) {
  return meshOnly && display.material === "neural" && display.effectMode !== "overlay"
    && display.effectMode !== "off" && (display.overlayStrength ?? 0) <= 0
    && (display.surface === "cyber" || display.surface === "lattice")
    && !display.sourcePicking && !display.compareEffects && display.speed > 0
    && display.state !== "OFFLINE" && display.state !== "SPEAKING";
}

// The cache uses physical pixels. Preserve derivative quads at the edges of the grid.
export function portraitBounds(box: Box3, width: number, height: number) {
  const x = Math.max(0, 2 * Math.floor((box.min.x + 1) * width / 4) - 2);
  const y = Math.max(0, 2 * Math.floor((box.min.y + 1) * height / 4) - 2);
  const right = Math.min(width, Math.ceil((box.max.x + 1) * width / 2) + 2);
  const top = Math.min(height, Math.ceil((box.max.y + 1) * height / 2) + 2);
  if (!(right > x && top > y) || (right - x) * (top - y) > 1024 * 1024) return;
  return new Vector4(x, y, right - x, top - y);
}

// Project the neutral mesh once per capture. Rotating a world-space box and
// boxing it again includes empty corners, especially in the angled lattice view.
export function latticeProjection(root: Object3D, camera: PerspectiveCamera) {
  const projection = new Matrix4().multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
  const transform = new Matrix4();
  const point = new Vector3();
  const bounds = new Box3();
  let remaining = 65536;
  root.traverseVisible((mesh) => {
    if (remaining < 0 || !(mesh instanceof Mesh)) return;
    const position = mesh.geometry.attributes.position;
    if (!position || mesh instanceof InstancedMesh || mesh instanceof SkinnedMesh
      || mesh.morphTargetInfluences?.some((weight: number) => weight !== 0)) {
      remaining = -1;
      return;
    }
    remaining -= position.count;
    if (remaining < 0) return;
    transform.multiplyMatrices(projection, mesh.matrixWorld);
    for (let i = 0; i < position.count; i++) {
      bounds.expandByPoint(point.fromBufferAttribute(position, i).applyMatrix4(transform));
    }
  });
  return remaining < 0 || bounds.isEmpty() ? undefined : bounds;
}

// Extra room for the coarsest sampled mip, its bilinear footprint and the scatter offset.
export function portraitBloomBounds(bounds: Vector4, width: number, height: number, sparkLeft?: number) {
  const lod = Math.max(1, Math.min(3.2, Math.log2(height / 160))) + 1.8;
  const pad = Math.ceil(3 * 2 ** Math.ceil(lod)) + 2;
  // Include the screen-space rails and the dim exponential tails of the LEDs.
  const extent = Math.min(0.337 * height, width * 0.45) + 0.21 * height;
  const left = Math.max(0, Math.min(bounds.x - pad,
    sparkLeft === undefined ? Math.floor(width / 2 - extent) : Math.floor(sparkLeft) - pad));
  const right = sparkLeft === undefined
    ? Math.min(width, Math.max(bounds.x + bounds.z + pad, Math.ceil(width / 2 + extent))) : width;
  if (right - left >= width) return;
  return new Vector4(left, 0, right - left, height);
}

export function createStudioPortrait(renderer: WebGLRenderer, uniforms: Uniforms) {
  if (!renderer.extensions.has("EXT_color_buffer_float")) return;
  const options = { type: HalfFloatType, minFilter: NearestFilter, magFilter: NearestFilter } as const;
  const base = new WebGLRenderTarget(1, 1, { ...options, depthTexture: new DepthTexture(1, 1) });
  const detail = new WebGLRenderTarget(1, 1, options);
  const trace = new WebGLRenderTarget(1, 1, options);
  const paint = new WebGLRenderTarget(1, 1, options);
  const region = new Vector4();
  const shader = new ShaderMaterial({
    uniforms: {
      ...uniforms, region: { value: region }, cyber: { value: false },
      baseMap: { value: base.texture }, detailMap: { value: detail.texture },
      traceMap: { value: trace.texture }, depthMap: { value: base.depthTexture },
      paintMap: { value: paint.texture }, painted: { value: false },
    },
    vertexShader: `
      uniform vec4 region;
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = vec4((region.xy + uv * region.zw) * 2. - 1., 0., 1.);
      }`,
    fragmentShader: `
      varying vec2 vUv;
      uniform sampler2D baseMap, detailMap, traceMap, depthMap, paintMap;
      uniform float uSweepTime, uGlow, uActivity, uGradation;
      uniform bool cyber, uCustomTint, painted;
      uniform vec3 uTint;
      ${cyberLighting}
      ${latticeLighting}
      void main() {
        vec4 base = texture2D(baseMap, vUv);
        if (base.a == 0.) discard;
        vec3 detail = texture2D(detailMap, vUv).rgb;
        vec3 light = base.rgb;
        // The mouth interior uses its original vertex colors and zero detail.
        float weight = detail.z;
        if (cyber) {
          vec3 trace = texture2D(traceMap, vUv).rgb;
          weight = trace.z;
          trace.z = 1. - smoothstep(0.04, mix(0.58, 0.26, uGradation), trace.y);
          light = cyberLight(light, detail, trace);
        } else if (detail.z > 0.) {
          light = latticeLight(vec3(0.0006, 0.0009, 0.0026), base.rgb, detail.xy);
        }
        if (weight > 0.) {
          if (uCustomTint) light = uTint * max(light.r, max(light.g, light.b));
          if (painted) {
            float faceLight = 0.21 + min(0.65, dot(light, vec3(0.2126, 0.7152, 0.0722)));
            light = weight * light + texture2D(paintMap, vUv).rgb * faceLight;
          }
        }
        gl_FragDepth = texture2D(depthMap, vUv).r;
        gl_FragColor = vec4(light, 1.);
      }`,
  });
  const plane = new Mesh(new PlaneGeometry(2, 2), shader);
  plane.frustumCulled = false;
  let cached: AvatarDisplay | undefined;
  let bounds: Vector4 | undefined;
  let skipped = false;

  function bloomRegion(display: AvatarDisplay, rect: Vector4, camera: PerspectiveCamera, width: number, height: number) {
    if (display.surface === "cyber") return portraitBloomBounds(rect, width, height, undefined);
    if (display.origin) return;
    // Visible lattice seeds start at view x > .29, drift by at most .26
    // before scaling outwards and have a maximum sprite radius of 20 px.
    // A user-defined origin can send them anywhere on the canvas.
    const sparkLeft = (1 - camera.projectionMatrix.elements[8]) * width / 2 - 20;
    return portraitBloomBounds(rect, width, height, sparkLeft);
  }

  function capture(display: AvatarDisplay, root: Object3D, scene: Scene, camera: PerspectiveCamera,
    mouth: MeshBasicMaterial, sparks: Object3D | undefined, painted: boolean) {
    const { width, height } = renderer.domElement;
    shader.uniforms.painted.value = painted;
    root.updateWorldMatrix(true, true);
    camera.updateMatrixWorld();
    const box = new Box3().setFromObject(root).applyMatrix4(camera.matrixWorldInverse);
    if (box.max.z >= -camera.near) return false;
    const projected = display.surface === "lattice" ? latticeProjection(root, camera) : undefined;
    const rect = portraitBounds(projected ?? box.applyMatrix4(camera.projectionMatrix), width, height);
    if (!rect) return false;
    const cyber = display.surface === "cyber";
    region.set(rect.x / width, rect.y / height, rect.z / width, rect.w / height);
    shader.uniforms.cyber.value = cyber;
    const previous = renderer.getRenderTarget();
    const color = mouth.color.clone();
    const visible = sparks?.visible;
    try {
      if (sparks) sparks.visible = false;
      const targets = [base, detail, cyber ? trace : null, painted ? paint : null];
      for (const [index, target] of targets.entries()) {
        if (!target) continue;
        target.setSize(rect.z, rect.w);
        target.viewport.set(-rect.x, -rect.y, width, height);
        renderer.setRenderTarget(target);
        uniforms.uCachePass.value = 3 + index;
        if (index) mouth.color.set(0);
        renderer.render(scene, camera);
      }
    } finally {
      if (sparks) sparks.visible = !!visible;
      mouth.color.copy(color);
      uniforms.uCachePass.value = 0;
      renderer.setRenderTarget(previous);
    }
    bounds = bloomRegion(display, rect, camera, width, height);
    return true;
  }

  return {
    render(display: AvatarDisplay, root: Object3D, scene: Scene, camera: PerspectiveCamera,
      layers: { mouth: MeshBasicMaterial; sparks?: Object3D; painted: boolean }, draw: (bounds?: Vector4) => void) {
      const { mouth, sparks, painted } = layers;
      if (!cached || cached.surface !== display.surface || !sameSweepBase(cached, display)
        || cached.origin !== display.origin || cached.view !== display.view || painted !== shader.uniforms.painted.value) {
        skipped = !capture(display, root, scene, camera, mouth, sparks, painted);
        cached = display;
      }
      if (skipped) return false;
      const visible = root.visible;
      try {
        root.visible = false;
        scene.add(plane);
        draw(bounds);
      } finally {
        scene.remove(plane);
        root.visible = visible;
      }
      return true;
    },
    invalidate() { cached = undefined; },
    dispose() {
      base.dispose();
      detail.dispose();
      trace.dispose();
      paint.dispose();
      plane.geometry.dispose();
      shader.dispose();
    },
  };
}
