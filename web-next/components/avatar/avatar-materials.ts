import {
  ACESFilmicToneMapping, Color, DirectionalLight, Group, HemisphereLight, Material, MeshBasicMaterial,
  MeshPhongMaterial, MeshStandardMaterial, NoToneMapping,
  PMREMGenerator, SRGBColorSpace, Texture, Vector2, Vector4, type Scene, type WebGLRenderer, type WebGLRenderTarget,
} from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import type { AvatarFaceRegion } from "@/lib/avatar/model-library";
import type { AvatarDisplay, AvatarFaceSupport } from "./avatar-state";
import { avatarFaceRegionAttribute, type AvatarFaceRegionFit } from "./avatar-face-fit";

export function createAvatarMaterials(scene: Scene, renderer: WebGLRenderer) {
  const effects = new Group();
  const studio = new Group();
  const light = (color: number, strength: number, x: number, y: number, z: number) => {
    const lamp = new DirectionalLight(color, strength);
    lamp.position.set(x, y, z);
    return lamp;
  };
  effects.add(new HemisphereLight(0xd2f5ff, 0x263e48, 1.9),
    light(0xddfaff, 2.8, -2.5, 3.6, 4), light(0x55e7ed, 2.6, 3.2, 1, -3));
  studio.add(new HemisphereLight(0xfffaff, 0xffefd9, 0.68),
    light(0xfff2dc, 2.1, 3, 5, 4), light(0xd4e7ff, 1.05, -3, 1, 3), light(0xffffee, 2.2, -1, 2, -2));
  scene.add(effects, studio);
  const skin = new MeshStandardMaterial({ roughness: 0.68, transparent: true });
  let environment: WebGLRenderTarget | undefined;
  let mode: AvatarDisplay["material"] | undefined;

  function invalidateLighting() {
    scene.environment = null;
    environment?.dispose();
    environment = undefined;
    mode = undefined;
  }

  function updateLighting(nextMode: AvatarDisplay["material"]) {
    if (mode === nextMode) return;
    mode = nextMode;
    const original = mode === "original";
    studio.visible = original || mode === "color" || mode === "texture";
    effects.visible = !studio.visible;
    if (original && !environment) {
      const room = new RoomEnvironment();
      const generator = new PMREMGenerator(renderer);
      try {
        environment = generator.fromScene(room, 0.03);
      } finally {
        generator.dispose();
        room.dispose();
      }
    }
    scene.environment = original ? environment?.texture ?? null : null;
    scene.environmentIntensity = 0.76;
    renderer.toneMapping = original ? ACESFilmicToneMapping : NoToneMapping;
    renderer.toneMappingExposure = original ? 0.63 : 1;
  }

  function update(display: AvatarDisplay, flipY: boolean, opacity: number) {
    updateLighting(display.material);
    const image = mode === "texture" ? display.skinTexture : undefined;
    if (skin.map?.image !== image || (skin.map && skin.map.flipY !== flipY)) {
      skin.map?.dispose();
      skin.map = image ? new Texture(image) : null;
      if (skin.map) {
        skin.map.flipY = flipY;
        skin.map.colorSpace = SRGBColorSpace;
        skin.map.needsUpdate = true;
      }
      skin.needsUpdate = true;
    }
    skin.color.set(image ? "#ffffff" : display.skinColor ?? "#c78c68");
    skin.opacity = opacity;
    return skin;
  }

  return {
    update,
    invalidateLighting,
    dispose() {
      invalidateLighting();
      skin.map?.dispose();
      skin.dispose();
    },
  };
}

const faceRegionFragment = `
varying vec4 vAvatarFaceRegion;
uniform int uRegionIrisMode, uRegionLipMode;
uniform float uRegionIrisStrength, uRegionLipStrength, uRegionEyeOpen;
uniform vec3 uRegionIrisColor, uRegionLipColor;
uniform sampler2D uRegionIrisMap, uRegionLipMap;
#ifdef AVATAR_PROJECTED_REGIONS
  uniform vec4 uRegionLeftIris, uRegionRightIris;
  uniform vec4 uRegionLids[21];
  uniform bool uRegionSkin;
  uniform vec2 uRegionLips[21];
  uniform vec2 uRegionMouth;

  vec2 lipBorder(float u) {
    float column = 10. * (u + 1.);
    int i = min(19, int(column));
    float t = column - float(i);
    vec2 a = uRegionLips[i], b = uRegionLips[i + 1];
    vec2 start = 0.5 * (b - uRegionLips[max(0, i - 1)]);
    vec2 end = 0.5 * (uRegionLips[min(20, i + 2)] - a);
    vec2 curve = mix(a, b, smoothstep(0., 1., t)) + t * (1. - t) * mix(start, -end, t);
    return clamp(curve, min(a, b), max(a, b));
  }
#endif

vec4 avatarIrisLayer(vec2 uv, float edge) {
  if (uRegionIrisMode == 0 || edge <= 0.) return vec4(0.);
  vec2 centered = 2. * uv - 1.;
  float radius = length(centered);
  vec4 pigment = vec4(uRegionIrisColor, 1.);
  if (uRegionIrisMode == 2) {
    pigment = texture2D(uRegionIrisMap, uv);
  } else {
    float angle = atan(centered.y, centered.x + 0.00001);
    float fiber = sin(57. * angle + 4. * sin(13. * angle) + 5. * radius);
    float flecks = sin(31. * angle - 7. * radius) * sin(12. * angle + radius);
    pigment.rgb *= (0.82 + 0.11 * fiber + 0.19 * flecks) * (1. - 0.65 * smoothstep(0.78, 0.99, radius));
  }
  float pupil = 1. - smoothstep(0.25, 0.38, radius);
  pigment.rgb = mix(pigment.rgb, vec3(0.006, 0.005, 0.004), 0.90 * pupil);
  pigment.a *= edge * uRegionIrisStrength * smoothstep(0., 0.12, uRegionEyeOpen);
  return pigment;
}

vec4 avatarLipLayer(vec2 uv, float edge) {
  if (uRegionLipMode == 0 || edge <= 0.) return vec4(0.);
  vec4 pigment = uRegionLipMode == 2 ? texture2D(uRegionLipMap, uv) : vec4(uRegionLipColor, 1.);
  // Keep the underlying complexion visible even at full pigment strength.
  pigment.a *= edge * uRegionLipStrength * 0.82;
  return pigment;
}

vec4 avatarFaceLayer() {
  vec4 p = vAvatarFaceRegion;
  #ifdef AVATAR_PROJECTED_REGIONS
    if (!gl_FrontFacing) return vec4(0.);
    bool leftEye = p.x < 0.;
    vec4 iris = leftEye ? uRegionLeftIris : uRegionRightIris;
    float eyeX = (p.x - iris.x) / iris.z;
    if (abs(eyeX) < 2.5 && abs(p.y - iris.y) < iris.z && abs(p.z - iris.w) < 2. * iris.z) {
      if (uRegionIrisMode == 0) return vec4(0.);
      // The eyelid boundaries stay attached to the rest mesh. Sample the iris
      // at the deformed height so the pupil stays round behind moving lids.
      float column = 4. * (eyeX + 2.5);
      int i = min(19, int(column));
      vec4 pair = mix(uRegionLids[i], uRegionLids[i + 1], column - float(i));
      vec2 rim = leftEye ? pair.xy : pair.zw;
      float clearance = min(p.y - rim.x, rim.y - p.y) / iris.z;
      if (clearance <= 0.) return vec4(0.);
      float visible = smoothstep(0., 0.035, clearance);
      float y = p.y + p.w * (1. - uRegionEyeOpen);
      vec2 irisPoint = vec2(eyeX, (y - iris.y) / iris.z);
      float disk = 1. - smoothstep(0.92, 1., length(irisPoint));
      vec4 pigment = avatarIrisLayer(0.5 + 0.5 * irisPoint, disk * visible);
      // Only a replacement complexion covers the sclera with skin. Keep
      // the original eye material intact on textured and metallic models.
      if (uRegionSkin) {
        float white = smoothstep(0., 0.7, uRegionIrisStrength) * smoothstep(0., 0.15, uRegionEyeOpen);
        white *= smoothstep(0., 0.12, clearance) * (1. - smoothstep(1.7, 2.5, abs(eyeX))) * (1. - disk);
        float alpha = pigment.a + white;
        pigment.rgb = (pigment.rgb * pigment.a + vec3(0.70, 0.685, 0.64) * white) / max(alpha, 0.00001);
        pigment.a = alpha;
      }
      pigment.rgb *= mix(0.58, 1., smoothstep(0., 0.42, (rim.y - p.y) / iris.z));
      return pigment;
    }

    float lipU = (p.x - uRegionMouth.x) / uRegionMouth.y;
    if (abs(lipU) >= 1. || p.z < 0.38) return vec4(0.);
    vec2 border = lipBorder(lipU);
    float height = max(0.001, border.y - border.x);
    float v = (p.y - border.x) / height;
    if (v <= 0. || v >= 1.) return vec4(0.);
    float feather = max(0.18, 0.065 * uRegionMouth.y / height);
    float borderFade = smoothstep(0., feather, v) * smoothstep(0., 1.12 * feather, 1. - v);
    // Let more skin show through near the outer rims and the commissures.
    float saturation = 0.68 + 0.24 * (1. - smoothstep(0., 0.50, abs(v - 0.48)));
    float edge = saturation * borderFade * (1. - smoothstep(0.54, 0.98, abs(lipU)));
    return avatarLipLayer(vec2(0.5 + 0.5 * lipU, v), edge);
  #elif defined(AVATAR_NATIVE_IRIS)
    return avatarIrisLayer(p.xy, 1.);
  #else
    return avatarLipLayer(p.xy, 1.);
  #endif
}
`;

export function createAvatarFaceMaterial(
  support: AvatarFaceSupport, fit: AvatarFaceRegionFit | undefined, neural: Material,
) {
  function regionUniforms() {
    return {
      mode: { value: 0 },
      strength: { value: 0 },
      color: { value: new Color() },
      map: { value: null as Texture | null },
    };
  }
  const iris = regionUniforms();
  const lips = regionUniforms();
  const eyeOpen = { value: 1 };
  const uniforms = {
    uRegionIrisMode: iris.mode, uRegionIrisStrength: iris.strength, uRegionIrisColor: iris.color, uRegionIrisMap: iris.map,
    uRegionLipMode: lips.mode, uRegionLipStrength: lips.strength, uRegionLipColor: lips.color, uRegionLipMap: lips.map,
    uRegionEyeOpen: eyeOpen,
    uRegionSkin: { value: false },
    uRegionLeftIris: { value: new Vector4(...(fit?.left ?? [])) },
    uRegionRightIris: { value: new Vector4(...(fit?.right ?? [])) },
    uRegionLids: { value: fit?.lids },
    uRegionLips: { value: fit?.lips },
    uRegionMouth: { value: new Vector2(...(fit?.mouth ?? [])) },
  };
  type Paintable = MeshBasicMaterial | MeshStandardMaterial | MeshPhongMaterial;
  type Mapping = AvatarFaceRegion | "projected";
  const cache = new Map<Mapping, Map<Material, Paintable>>();

  function updateRegion(
    region: AvatarFaceRegion, target: ReturnType<typeof regionUniforms>, face: AvatarDisplay["face"],
  ) {
    const settings = support[region] ? face?.[region] : undefined;
    const image = settings?.texture;
    if (target.map.value?.image !== image) {
      target.map.value?.dispose();
      target.map.value = image ? new Texture(image) : null;
      if (target.map.value) {
        target.map.value.colorSpace = SRGBColorSpace;
        target.map.value.needsUpdate = true;
      }
    }
    target.strength.value = settings?.strength ?? 0;
    target.mode.value = settings?.mode === "color" ? 1 : settings?.mode === "texture" && image ? 2 : 0;
    if (target.mode.value === 1 && settings) target.color.value.set(settings.color);
  }

  function paintable(base: Material | undefined): base is Paintable {
    return base instanceof MeshBasicMaterial || base instanceof MeshStandardMaterial || base instanceof MeshPhongMaterial;
  }

  function update(face: AvatarDisplay["face"], openness: number, base?: Material, mode?: AvatarDisplay["material"]) {
    updateRegion("iris", iris, face);
    updateRegion("lips", lips, face);
    eyeOpen.value = openness;
    uniforms.uRegionSkin.value = mode === "color" || mode === "texture";
    // The skin and the built-in materials change in place without replacing
    // mesh materials. Mirror those changes only for the current base.
    if (paintable(base)) {
      for (const materials of cache.values()) {
        const painted = materials.get(base);
        if (!painted) continue;
        painted.opacity = base.opacity;
        painted.color.copy(base.color);
        if (painted.map !== base.map) {
          painted.map = base.map;
          painted.needsUpdate = true;
        }
      }
    }
    return (iris.mode.value !== 0 && iris.strength.value > 0) || (lips.mode.value !== 0 && lips.strength.value > 0);
  }

  function cloneBase(base: Paintable, mapping: Mapping) {
    const painted = base.clone();
    const isProjected = mapping === "projected";
    const define = isProjected ? "#define AVATAR_PROJECTED_REGIONS\n" : mapping === "iris" ? "#define AVATAR_NATIVE_IRIS\n" : "";
    const attribute = isProjected ? `attribute vec4 ${avatarFaceRegionAttribute};\n` : "";
    const coordinates = isProjected ? avatarFaceRegionAttribute : "vec4(uv, 0., 0.)";
    const isNeural = base === neural;

    painted.customProgramCacheKey = () => `${base.customProgramCacheKey()}-avatar-face-${mapping}`;
    painted.onBeforeCompile = (shader, renderer) => {
      base.onBeforeCompile(shader, renderer);
      Object.assign(shader.uniforms, uniforms);
      shader.vertexShader = attribute + "varying vec4 vAvatarFaceRegion;\n" + shader.vertexShader.replace(
        "#include <begin_vertex>",
        `#include <begin_vertex>\n vAvatarFaceRegion = ${coordinates};`,
      );
      shader.fragmentShader = define + faceRegionFragment + shader.fragmentShader.replace(
        "#include <map_fragment>",
        `#include <map_fragment>
        vec4 avatarPaint = avatarFaceLayer();
        ${isNeural ? "if (uSurface == 0)" : ""}
        diffuseColor.rgb = mix(diffuseColor.rgb, avatarPaint.rgb, avatarPaint.a);`,
      );
      if (isNeural) {
        // Portrait effects can supply their own outgoing light independently
        // of the material's diffuse color, so carry the finish into that light.
        shader.fragmentShader = shader.fragmentShader.replace("#include <opaque_fragment>", `
          if (uSurface != 0) {
            float faceLight = 0.21 + min(0.65, dot(outgoingLight, vec3(0.2126, 0.7152, 0.0722)));
            outgoingLight = mix(outgoingLight, outgoingLight * 0.65 + avatarPaint.rgb * faceLight, avatarPaint.a);
          }
          #include <opaque_fragment>`);
      }
    };
    return painted;
  }

  function decorate(base: Material, mapping: Mapping) {
    if (!paintable(base)) return base;
    let materials = cache.get(mapping);
    if (!materials) {
      materials = new Map();
      cache.set(mapping, materials);
    }
    let painted = materials.get(base);
    if (!painted) {
      painted = cloneBase(base, mapping);
      materials.set(base, painted);
    }
    return painted;
  }

  return {
    update,
    decorate,
    dispose() {
      for (const materials of cache.values()) {
        for (const material of materials.values()) material.dispose();
      }
      iris.map.value?.dispose();
      lips.map.value?.dispose();
    },
  };
}
