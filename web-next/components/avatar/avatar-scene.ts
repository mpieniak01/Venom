import {
  Color, DoubleSide, Group, MathUtils, Matrix4, MeshBasicMaterial, MeshStandardMaterial,
  PerspectiveCamera, Scene, Vector3, Vector4, WebGLRenderer,
} from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import type { Material, Object3D } from "three";
import type { AvatarEffectSource } from "@/lib/avatar/effect-presets";
import { avatarFrontAngles, disposeAvatarModel, loadAvatarModel, prepareAvatarModel, type AvatarModelSource } from "./avatar-model";
import { createAvatarFaceMaterial, createAvatarMaterials } from "./avatar-materials";
import { animateAvatarFace, avatarLighting, type AvatarDisplay } from "./avatar-state";
import { sampleAvatarSurface } from "./avatar-sampling";
import { createConversationFrameGate, idleSweepDelta } from "./avatar-frame-rate";
import { createConversationMotion } from "./conversation-motion";
import { createAvatarSparks, sparkSurfaceIds } from "./avatar-sparks";
import { createAvatarSourcePicking } from "./avatar-source-picking";
import { crystalSurface } from "./crystal-surface";
import { cyberSurface } from "./cyber-surface";
import { eclipseSurface } from "./eclipse-surface";
import { latticeSurface } from "./lattice-surface";
import { novaSurface } from "./nova-surface";
import { hologramSurface } from "./hologram-surface";
import { createAvatarBloom } from "./avatar-bloom";
import { cameraPitch, faceShader, portraitFraming } from "./avatar-face-fit";

const surfaces = {
  crystal: { id: sparkSurfaceIds.crystal, yaw: -0.56 },
  eclipse: { id: sparkSurfaceIds.eclipse, yaw: 1.08 },
  cyber: { id: 3, yaw: 0 },
  lattice: { id: sparkSurfaceIds.lattice, yaw: 0.53 },
  nova: { id: sparkSurfaceIds.nova, yaw: 0 },
  hologram: { id: sparkSurfaceIds.hologram, yaw: 0 },
};

// Keep the same lens and lighting when switching between saved copies of a portrait.
const portraits = {
  cyber: { zoom: 0.18, top: 0.023, left: 0, bloom: 0.42 },
  lattice: { zoom: 0.04, top: 0.035, left: 0.073, bloom: 0.57 },
  nova: { zoom: 0.56, top: 0.048, left: 0, bloom: 0.68 },
  hologram: { zoom: 0.27, top: 0.088, left: 0, bloom: 1 },
  crystal: null,
  eclipse: null,
};

function createNeuralMaterial(compact: boolean) {
  const uniforms = {
    uSurface: { value: 0 },
    uOverlay: { value: false },
    uFaceTransform: { value: new Matrix4() },
    uFaceShape: { value: new Vector4(0, 0, 0, 0) },
    uEyeShape: { value: new Vector4() },
    uHeight: { value: 1 },
    uOpacity: { value: 1 },
    uTime: { value: 0 },
    uSweepTime: { value: 0 },
    uDensity: { value: 0 },
    uGlow: { value: 0 },
    uVertical: { value: false },
    uGradation: { value: 0 },
    uHasOrigin: { value: false },
    uOrigin: { value: new Vector3() },
    uActivity: { value: 0 },
    uEyeOpen: { value: 1 },
    uTint: { value: new Color(avatarLighting("IDLE", compact).color) },
  };
  const material = new MeshStandardMaterial({ color: 0x879ba6, metalness: 0.38, roughness: 0.38, transparent: true });
  if (compact) material.defines = { ...material.defines, COMPACT_AVATAR: 1 };
  material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, uniforms);
    shader.vertexShader = "varying vec3 vAvatarSurface;\n" + shader.vertexShader.replace(
      "#include <begin_vertex>",
      `#include <begin_vertex>
      vec4 avatarRestPosition = vec4(position, 1.0);
      #ifdef USE_INSTANCING
        avatarRestPosition = instanceMatrix * avatarRestPosition;
      #endif
      vAvatarSurface = (modelMatrix * avatarRestPosition).xyz;`,
    );
    shader.fragmentShader = `
      varying vec3 vAvatarSurface;
      uniform float uTime, uSweepTime, uDensity, uGlow, uActivity, uEyeOpen;
      uniform float uGradation;
      uniform bool uVertical;
      uniform bool uOverlay;
      uniform bool uHasOrigin;
      uniform int uSurface;
      uniform vec3 uTint;
      uniform vec3 uOrigin;
      ${faceShader}
      float avatarHash(vec3 cell) {
        return fract(sin(dot(cell, vec3(127.1, 311.7, 74.7))) * 43758.5453);
      }
    ` + shader.fragmentShader.replace("#include <emissivemap_fragment>", `
      #include <emissivemap_fragment>
      if (uSurface == 0) {
        vec3 grid = vAvatarSurface * mix(136.0, 100.0, uGradation);
        #ifdef COMPACT_AVATAR
          // Keep the dots resolvable at 192-240 px without another render pass.
          grid *= 0.40;
        #endif
        float seed = avatarHash(floor(grid));
        float particle = 1.0 - smoothstep(mix(0.10, 0.15, uGradation), mix(0.47, 0.43, uGradation), length(fract(grid) - 0.5));
        particle *= step(1.0 - uDensity, seed);
        float sweep = uVertical ? vAvatarSurface.y * 19.0 + vAvatarSurface.z * 11.0
          : vAvatarSurface.x * -28.0 + vAvatarSurface.z * 17.0;
        float jitter = seed * mix(1.8, 5.0, uGradation);
        #ifdef COMPACT_AVATAR
          sweep *= 0.38;
          jitter *= 0.22;
        #endif
        float pulse = pow(0.5 + 0.5 * sin(sweep - uSweepTime + jitter), mix(3.0, 5.0, uGradation));
        float sourceGlow = 0.0;
        if (uHasOrigin) {
          vec3 fromOrigin = vAvatarSurface - uOrigin;
          // Make the wave travel farther along the selected axis.
          vec3 stretch = uVertical ? vec3(3.4, 1.0, 2.0) : vec3(1.0, 3.4, 2.0);
          float travel = length(fromOrigin * stretch);
          #ifdef COMPACT_AVATAR
            float wave = 0.5 + 0.5 * cos(travel * 7.0 - uSweepTime);
          #else
            float wave = 0.5 + 0.5 * cos(travel * 15.0 - uSweepTime);
          #endif
          float fade = 1.0 - smoothstep(0.3, mix(1.8, 1.2, uGradation), travel);
          pulse = pow(wave, mix(3.0, 5.0, uGradation)) * fade;
          sourceGlow = (1.0 - smoothstep(0.035, 0.24, length(fromOrigin))) * (0.3 + wave * 0.22);
        }
        vec3 soft = diffuseColor.rgb * (0.77 + 0.22 * particle);
        vec3 sharp = mix(diffuseColor.rgb * 0.24, vec3(0.65, 0.83, 0.86), particle * 0.85);
        diffuseColor.rgb = mix(soft, sharp, uGradation);
        float emission = mix(0.035 + pulse * 0.13 + particle * (0.14 + pulse * 3.0),
          particle * (0.13 + pulse * 2.7), uGradation);
        #ifdef COMPACT_AVATAR
          float rim = 1.0 - abs(normal.z);
          emission += uDensity * (0.22 * pulse + rim * rim * (0.32 + 1.15 * pulse));
        #endif
        totalEmissiveRadiance += uTint * uGlow * uActivity * (emission + sourceGlow);
      }
    `).replace("#include <opaque_fragment>", `
      if (uSurface == ${surfaces.crystal.id}) ${crystalSurface}
      else if (uSurface == ${surfaces.eclipse.id}) ${eclipseSurface}
      else if (uSurface == ${surfaces.cyber.id}) ${cyberSurface}
      else if (uSurface == ${surfaces.lattice.id}) ${latticeSurface}
      else if (uSurface == ${surfaces.nova.id}) ${novaSurface}
      else if (uSurface == ${surfaces.hologram.id}) ${hologramSurface}
      else if (uOverlay) outgoingLight = totalEmissiveRadiance * 3.0;
      #include <opaque_fragment>
    `);
  };
  return { material, uniforms };
}

export function mountAvatarScene(
  container: HTMLElement, getDisplay: () => AvatarDisplay, onContextFailure: (failed: boolean) => void,
  onSourcePicked: (source: AvatarEffectSource) => void,
  compact = false,
) {
  const renderer = new WebGLRenderer({ alpha: true, antialias: true });
  const scene = new Scene();
  const camera = new PerspectiveCamera(35, 1, 0.05, 32);
  const turntable = new Group();
  const { material, uniforms } = createNeuralMaterial(compact);
  const clay = new MeshStandardMaterial({ color: 0xb9bec1, roughness: 0.72, transparent: true });
  const mouth = new MeshBasicMaterial({ vertexColors: true, transparent: true, side: DoubleSide });
  const tint = new Color();
  const controls = new OrbitControls(camera, renderer.domElement);
  const sourcePicking = createAvatarSourcePicking(renderer.domElement, camera, turntable, onSourcePicked);
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");

  controls.enablePan = false;
  controls.enableZoom = false;
  controls.enableDamping = true;
  controls.minPolarAngle = Math.PI * 0.15;
  controls.maxPolarAngle = Math.PI * 0.85;
  const portraitView = (display: AvatarDisplay) =>
    display.material === "neural" || display.keepNeuralFraming ? display.surface : undefined;
  let cameraSurface = portraitView(getDisplay());
  let model: ReturnType<typeof prepareAvatarModel> | undefined;
  let faceMaterial: ReturnType<typeof createAvatarFaceMaterial> | undefined;
  let faceActive = false;
  let bloom: ReturnType<typeof createAvatarBloom> | undefined;
  const distance = () => (cameraSurface ? 4.22 : 4.71) * Math.max(1, 0.9 / camera.aspect);
  const framePortrait = () => {
    const portrait = cameraSurface && portraits[cameraSurface];
    const fit = Math.min(camera.aspect, 1);
    const framing = portrait && model?.faceFit
      ? portraitFraming(model.faceFit, portrait.zoom, distance(), camera.fov, fit) : undefined;
    camera.zoom = framing?.scale ?? 1 + (portrait?.zoom ?? 0) * fit;
    camera.setViewOffset(camera.aspect, 1, (portrait?.left ?? 0) * fit,
      framing?.top ?? (portrait?.top ?? 0) * fit, camera.aspect, 1);
  };
  const start = () => {
    framePortrait();
    const yaw = cameraSurface ? surfaces[cameraSurface].yaw : 0.154;
    camera.position.set(Math.sin(yaw), cameraPitch, Math.cos(yaw)).setLength(distance());
  };
  start();
  controls.update();

  const materials = createAvatarMaterials(scene, renderer);
  scene.add(turntable);

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, compact ? 1.25 : 1.75));
  renderer.domElement.setAttribute("aria-hidden", "true");
  renderer.domElement.className = "absolute inset-0 h-full w-full cursor-grab active:cursor-grabbing";
  container.append(renderer.domElement);
  let dirty = true;
  let moving = false;
  let outside = false;
  const onCameraChange = () => { moving = true; };
  if (compact) controls.addEventListener("change", onCameraChange);
  const visibility = compact && typeof IntersectionObserver !== "undefined"
    ? new IntersectionObserver(([entry]) => { outside = !entry.isIntersecting; })
    : undefined;
  visibility?.observe(container);
  const resize = new ResizeObserver(() => {
    const { clientWidth: width, clientHeight: height } = container;
    if (!width || !height) return;
    dirty = true;
    camera.aspect = width / height;
    framePortrait();
    camera.position.setLength(distance());
    controls.update();
    renderer.setSize(width, height, false);
    uniforms.uHeight.value = renderer.domElement.height;
  });
  resize.observe(container);

  let sparks: ReturnType<typeof createAvatarSparks> | undefined;
  let sampling: ReturnType<typeof sampleAvatarSurface> | undefined;
  const clockStart = performance.now();
  let lastFrame = clockStart;
  let phase = 0;
  let comparisonStarted: number | undefined;
  let comparisonDuration = 0;
  let currentMaterial: AvatarDisplay["material"] | undefined;
  let flipY = true;

  function updateFaceFit(front: AvatarDisplay["front"]) {
    const fit = model?.faceFit;
    if (!fit) {
      uniforms.uFaceShape.value.w = 0;
      return;
    }
    uniforms.uFaceTransform.value.makeRotationY(avatarFrontAngles[fit.front] - avatarFrontAngles[front])
      .premultiply(fit.transform);
    uniforms.uEyeShape.value.copy(fit.eye);
    uniforms.uFaceShape.value.copy(fit.shape);
  }

  function comparisonElapsed(now: number, comparing: boolean, view: AvatarDisplay["surface"]) {
    if (comparing) {
      comparisonStarted ??= now;
    } else {
      if (comparisonStarted !== undefined) {
        comparisonDuration += now - comparisonStarted;
        comparisonStarted = undefined;
      }
      if (cameraSurface !== view) {
        cameraSurface = view;
        start();
      }
    }
    return motion.matches ? 0 : ((comparisonStarted ?? now) - clockStart - comparisonDuration) / 1000;
  }

  function avatarMaterial(display: AvatarDisplay, opacity: number) {
    const skin = materials.update(display, flipY, opacity);
    switch (display.material) {
      case "neural": return material;
      case "clay": return clay;
      case "original": return undefined;
      default: return skin;
    }
  }

  function updateSparks(root: Object3D, visible: boolean) {
    if (sparks) {
      sparks.visible = visible;
      return;
    }
    if (!visible) return;
    sampling ??= sampleAvatarSurface(root, compact);
    const batch = sampling.next();
    if (!batch.done) return;
    sampling = undefined;
    sparks = createAvatarSparks(batch.value, uniforms, compact);
    turntable.add(sparks);
  }

  function updateModel(
    display: AvatarDisplay, elapsed: number, surface: AvatarDisplay["surface"],
    overlay: number, chosenMaterial: Material | undefined, conversationBlink?: number,
  ) {
    if (!model) return;
    // Nova's fixed shoulder lights only belong in its original close-up.
    const showSparks = !!surface && surface in sparkSurfaceIds && !(surface === "nova" && (overlay > 0 || model.faceFit));
    updateSparks(model.root, showSparks);
    const { jaw, blink } = animateAvatarFace(
      conversationBlink === undefined ? display : { ...display, blink: display.blink ?? conversationBlink },
      elapsed, motion.matches,
    );
    const eyeOpen = model.morphs.some((morph) => morph.channel === "blink") ? 1 - blink : 1;
    uniforms.uEyeOpen.value = eyeOpen;
    const active = faceMaterial?.update(display.face, eyeOpen, chosenMaterial, display.material) ?? false;
    if (display.material !== currentMaterial || active !== faceActive) {
      model.applyMaterial(chosenMaterial, mouth, active ? faceMaterial?.decorate : undefined);
      currentMaterial = display.material;
      faceActive = active;
    }
    for (const morph of model.morphs) morph.weights[morph.index] = morph.channel === "jaw" ? jaw : blink;
  }

  function renderFrame(
    surface: AvatarDisplay["surface"], overlay: number, chosenMaterial: Material | undefined, glowStrength: number,
    viewCamera: PerspectiveCamera,
  ) {
    const portrait = surface && portraits[surface];
    const hasOverlay = overlay > 0;
    if (!model || !turntable.visible || (!portrait && !hasOverlay)) {
      renderer.render(scene, viewCamera);
      return;
    }
    bloom ??= createAvatarBloom(renderer, compact);
    const brackets = surface === "cyber" ? glowStrength * uniforms.uDensity.value * material.opacity : 0;
    const glow = glowStrength * (portrait?.bloom ?? 0);
    if (!hasOverlay) {
      bloom.render(scene, viewCamera, glow, brackets);
      return;
    }
    // Keep the native lighting, tone mapping and antialiasing of the base pass.
    const visible = sparks?.visible;
    if (sparks) sparks.visible = false;
    renderer.render(scene, viewCamera);
    if (sparks) sparks.visible = !!visible;
    model.applyMaterial(material, mouth);
    try {
      bloom.render(scene, viewCamera, glow, brackets, overlay);
    } finally {
      model.applyMaterial(chosenMaterial, mouth, faceActive ? faceMaterial?.decorate : undefined);
    }
  }

  const shouldRender = compact ? createConversationFrameGate() : undefined;
  const animateConversation = compact ? createConversationMotion() : undefined;
  let blinking = false;
  let previousDisplay: AvatarDisplay | undefined;
  let previousReduced = motion.matches;
  function drawConversation(now: number, display: AvatarDisplay) {
    if (!shouldRender) return true;
    const settled = motion.matches || (display.state === "OFFLINE" && !turntable.visible);
    const still = settled && !dirty && !sampling && previousDisplay === display && previousReduced === motion.matches;
    if (!shouldRender(now, display.state, document.hidden || outside, blinking, still, moving)) return false;
    dirty = false;
    moving = false;
    previousDisplay = display;
    previousReduced = motion.matches;
    return true;
  }
  renderer.setAnimationLoop((now) => {
    const display = getDisplay();
    controls.update();
    if (!drawConversation(now, display)) return;
    const delta = Math.min(compact ? 0.3 : 0.1, (now - lastFrame) / 1000);
    lastFrame = now;
    const overlay = display.overlayStrength ?? 0;
    const view = portraitView(display);
    const surface = overlay > 0 || display.material === "neural" ? display.surface : undefined;
    updateFaceFit(display.front);
    uniforms.uOverlay.value = overlay > 0;
    const elapsed = comparisonElapsed(now, !!display.compareEffects, view);
    uniforms.uSurface.value = surface ? surfaces[surface].id : 0;
    const { color, activity, tempo } = avatarLighting(display.state, compact);
    const response = motion.matches || display.compareEffects ? 1 : 1 - Math.exp(-delta * 5);
    if (!motion.matches && (!display.compareEffects || display.playComparedEffects)) {
      const rate = display.speed * tempo * 7;
      phase = (phase + delta * rate) % (2 * Math.PI);
      const sweep = uniforms.uSweepTime;
      const step = compact && display.state === "IDLE" ? idleSweepDelta(delta) : delta;
      sweep.value = (sweep.value + step * rate) % (2 * Math.PI);
    }
    uniforms.uTime.value = phase;
    uniforms.uDensity.value = display.density;
    uniforms.uGlow.value = display.glow;
    uniforms.uVertical.value = display.direction === "vertical";
    uniforms.uGradation.value = display.gradation;
    uniforms.uActivity.value = MathUtils.lerp(uniforms.uActivity.value, activity, response);
    uniforms.uTint.value.lerp(tint.setHex(color), response);
    const opacity = MathUtils.lerp(material.opacity, display.state === "OFFLINE" ? 0 : 1, response);
    material.opacity = opacity;
    clay.opacity = opacity;
    mouth.opacity = opacity;
    uniforms.uOpacity.value = opacity;
    turntable.visible = opacity > 0.01;
    turntable.rotation.y = avatarFrontAngles[display.front];
    uniforms.uHasOrigin.value = !!display.origin;
    if (display.origin) {
      turntable.localToWorld(uniforms.uOrigin.value.fromArray(display.origin.point));
    }
    const chosenMaterial = avatarMaterial(display, opacity);
    const pose = animateConversation?.(camera, display.state, elapsed, delta, motion.matches);
    blinking = !!pose?.blinking;
    updateModel(display, elapsed, surface, overlay, chosenMaterial, pose?.blink);
    sourcePicking.update(!!display.sourcePicking && turntable.visible, display.origin);
    renderFrame(surface, overlay, chosenMaterial, display.glow, pose?.camera ?? camera);
  });

  const onLost = (event: Event) => {
    event.preventDefault();
    onContextFailure(true);
  };
  const onRestored = () => {
    dirty = true;
    materials.invalidateLighting();
    onContextFailure(false);
  };
  const clearModel = () => {
    if (!model) return;
    sampling = undefined;
    sourcePicking.setModel(null);
    turntable.remove(model.root);
    if (sparks) {
      turntable.remove(sparks);
      sparks.geometry.dispose();
      sparks.material.dispose();
      sparks = undefined;
    }
    model.applyMaterial();
    disposeAvatarModel(model.root);
    faceMaterial?.dispose();
    faceMaterial = undefined;
    faceActive = false;
    currentMaterial = undefined;
    model = undefined;
  };
  renderer.domElement.addEventListener("webglcontextlost", onLost);
  renderer.domElement.addEventListener("webglcontextrestored", onRestored);
  return {
    async replaceModel(source: AvatarModelSource | null, signal: AbortSignal) {
      signal.throwIfAborted();
      dirty = true;
      clearModel();
      if (source === null) return;
      const next = await loadAvatarModel(source, signal);
      try {
        signal.throwIfAborted();
        flipY = !/\.(glb|gltf)$/i.test(typeof source === "string" ? source : source.name);
        const prepared = prepareAvatarModel(next, getDisplay().front, flipY);
        faceMaterial = createAvatarFaceMaterial(prepared.faceSupport, prepared.regionFit, material, flipY);
        model = prepared;
        dirty = true;
        turntable.add(prepared.root);
        sourcePicking.setModel(prepared.root);
        start();
        controls.update();
        return prepared.faceSupport;
      } catch (error) {
        disposeAvatarModel(next);
        throw error;
      }
    },
    resetCamera() {
      start();
      controls.update();
    },
    dispose() {
      renderer.setAnimationLoop(null);
      resize.disconnect();
      visibility?.disconnect();
      controls.removeEventListener("change", onCameraChange);
      controls.dispose();
      clearModel();
      sourcePicking.dispose();
      bloom?.dispose();
      materials.dispose();
      clay.dispose();
      material.dispose();
      mouth.dispose();
      renderer.domElement.removeEventListener("webglcontextlost", onLost);
      renderer.domElement.removeEventListener("webglcontextrestored", onRestored);
      renderer.dispose();
      renderer.forceContextLoss();
      renderer.domElement.remove();
    },
  };
}
