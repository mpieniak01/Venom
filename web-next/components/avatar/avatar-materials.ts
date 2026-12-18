import {
  ACESFilmicToneMapping, Color, DirectionalLight, Group, HemisphereLight, Material, MeshBasicMaterial,
  MathUtils, MeshPhongMaterial, MeshPhysicalMaterial, MeshStandardMaterial, NoToneMapping,
  PMREMGenerator, SRGBColorSpace, Texture, Vector2, Vector4, type Scene, type WebGLRenderer, type WebGLRenderTarget,
} from "three";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import type { AvatarFaceRegion } from "@/lib/avatar/model-library";
import { irisAtlas } from "@/lib/avatar/iris-presets";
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
  const effectLights = [new HemisphereLight(0xd2f5ff, 0x263e48, 1.9),
    light(0xddfaff, 2.8, -2.5, 3.6, 4), light(0x55e7ed, 2.6, 3.2, 1, -3)];
  const studioLights = [new HemisphereLight(0xfffaff, 0xffefd9, 0.68),
    light(0xfff2dc, 2.1, 3, 5, 4), light(0xd4e7ff, 1.05, -3, 1, 3), light(0xffffee, 2.2, -1, 2, -2)];
  const lamps = [...effectLights, ...studioLights].map((lamp) => ({ lamp, intensity: lamp.intensity }));
  effects.add(...effectLights);
  studio.add(...studioLights);
  scene.add(effects, studio);
  const skin = new MeshStandardMaterial({ roughness: 0.68, transparent: true });
  const pearl = new MeshPhysicalMaterial({
    color: 0xebe4f5, roughness: 0.32, clearcoat: 0.72, clearcoatRoughness: 0.18,
    iridescence: 0.65, iridescenceIOR: 1.4, transparent: true,
  });
  const copper = new MeshStandardMaterial({
    color: 0xf49c72, metalness: 0.94, roughness: 0.29, transparent: true,
  });
  let environment: WebGLRenderTarget | undefined;
  let mode: AvatarDisplay["material"] | undefined;
  let lightingDimmed = false;

  function invalidateLighting() {
    scene.environment = null;
    environment?.dispose();
    environment = undefined;
    mode = undefined;
  }

  function updateLighting(nextMode: AvatarDisplay["material"], dim: boolean) {
    if (mode === nextMode && lightingDimmed === dim) return;
    mode = nextMode;
    lightingDimmed = dim;
    const lightScale = dim ? 0.76 : 1;
    for (const { lamp, intensity } of lamps) lamp.intensity = intensity * lightScale;
    const useEnvironment = mode === "original" || mode === "pearl" || mode === "copper";
    studio.visible = useEnvironment || mode === "color" || mode === "texture" || mode === "natural";
    effects.visible = !studio.visible;
    if (useEnvironment && !environment) {
      const room = new RoomEnvironment();
      const generator = new PMREMGenerator(renderer);
      try {
        environment = generator.fromScene(room, 0.03);
      } finally {
        generator.dispose();
        room.dispose();
      }
    }
    scene.environment = useEnvironment ? environment?.texture ?? null : null;
    scene.environmentIntensity = 0.76 * lightScale;
    renderer.toneMapping = useEnvironment ? ACESFilmicToneMapping : NoToneMapping;
    renderer.toneMappingExposure = useEnvironment ? 0.63 : 1;
  }

  function update(display: AvatarDisplay, flipY: boolean, opacity: number) {
    updateLighting(display.material, display.dimLighting ?? false);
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
    let surface = skin;
    if (mode === "pearl") surface = pearl;
    if (mode === "copper") surface = copper;
    surface.opacity = opacity;
    return surface;
  }

  return {
    update,
    invalidateLighting,
    dispose() {
      invalidateLighting();
      skin.map?.dispose();
      skin.dispose();
      pearl.dispose();
      copper.dispose();
    },
  };
}

// Coordinates are measured in iris radii on the undeformed portrait, so
// the brows and skin detail follow each model through rotation and blinking.
const naturalComplexion = `
float skinGrain(vec2 cell) {
  vec3 p = fract(vec3(cell.xyx) * vec3(0.1031, 0.1030, 0.0973));
  p += dot(p, p.yzx + 33.33);
  return fract((p.x + p.y) * p.z);
}

vec3 complexion(vec3 skin) {
  vec3 p = vAvatarFaceRegion.xyz;
  vec4 eye = p.x < 0. ? uRegionLeftIris : uRegionRightIris;
  vec2 q = (p.xy - eye.xy) / eye.z;
  q.x *= sign(eye.x);
  float front = smoothstep(-3.8, -1.1, (p.z - eye.w) / eye.z);
  vec2 cheek = (q - vec2(0.55, -2.95)) / vec2(2.55, 1.8);
  float blush = exp(-dot(cheek, cheek));
  vec2 socket = q / vec2(2.05, 1.35);
  float shade = exp(-dot(socket, socket));
  float grain = skinGrain(floor(p.xy / eye.z * 21.)) - 0.5;
  vec3 tone = skin * vec3(1.05, 0.96, 0.98);
  tone *= 1. + vec3(0.12, -0.14, -0.04) * blush - vec3(0.28, 0.4, 0.34) * shade;
  tone *= 1. + 0.055 * grain;

  float u = clamp((q.x + 2.85) / 5.95, 0., 1.);
  float arc = 1.94 + 0.84 * sin(3.14 * u) - 0.45 * u;
  float width = mix(0.55, 0.09, u * u);
  // The blink morph also moves vertices above the lid. Evaluate the arch
  // at the current height so the brow keeps its thickness during a blink.
  float blinkOffset = vAvatarFaceRegion.w * (1. - uRegionEyeOpen) / eye.z;
  float h = (q.y + blinkOffset - arc) / width;
  float strand = skinGrain(floor(vec2(90. * u - h * (1. + 5. * u), h * 2.)));
  float brow = smoothstep(0., 0.15, u) * (1. - smoothstep(0.84, 1., u));
  brow *= 1. - smoothstep(0.18, 1.12, abs(h) + 0.28 * grain);
  tone = mix(tone, vec3(0.032, 0.014, 0.009), brow * (0.69 + 0.24 * strand));
  return mix(skin, tone, front);
}
`;

const faceRegionFragment = `
varying vec4 vAvatarFaceRegion;
uniform int uRegionIrisMode, uRegionLipMode;
uniform float uRegionIrisStrength, uRegionLipStrength, uRegionEyeOpen;
uniform vec3 uRegionIrisColor, uRegionLipColor;
uniform sampler2D uRegionIrisMap, uRegionLipMap;
#ifdef AVATAR_PROJECTED_REGIONS
  uniform vec4 uRegionLeftIris, uRegionRightIris;
  uniform vec4 uRegionLids[21];
  uniform float uScleraStrength;
  uniform vec2 uScleraEdge;
  uniform float uOuterDepth;
  uniform mat3 normalMatrix, uPortraitNormalToMesh;
  vec3 globeNormal = vec3(0.);
  float eyeSurface = 0.;
  float lidShadow = 0.;
  uniform vec2 uRegionLips[21];
  uniform vec2 uRegionMouth;
  uniform bool uNatural;
  ${naturalComplexion}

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
  if (uRegionIrisMode >= 2) {
    vec2 sampleUv = uv;
    if (uRegionIrisMode == 3) {
      sampleUv = vec2(${irisAtlas.u}, ${irisAtlas.v}) + uv * ${irisAtlas.scale};
    }
    pigment = texture2D(uRegionIrisMap, sampleUv);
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
    float reach = 2. + uOuterDepth * smoothstep(1., 2., leftEye ? -eyeX : eyeX);
    if (abs(eyeX) < 2.5 && abs(p.y - iris.y) < iris.z && abs(p.z - iris.w) < reach * iris.z) {
      if (uRegionIrisMode == 0 && uScleraStrength <= 0.) return vec4(0.);
      // The eyelid boundaries stay attached to the rest mesh. Sample the iris
      // at the deformed height so the pupil stays round behind moving lids.
      float column = 4. * (eyeX + 2.5);
      int i = min(19, int(column));
      vec4 pair = mix(uRegionLids[i], uRegionLids[i + 1], column - float(i));
      vec2 rim = leftEye ? pair.xy : pair.zw;
      float clearance = min(p.y - rim.x, rim.y - p.y) / iris.z;
      // Shade the tiny contact line on the lid without carrying iris colour onto it.
      float contact = (1. - smoothstep(0., 0.06, abs((rim.y - p.y) / iris.z)))
        * smoothstep(0., 0.3, (rim.y - rim.x) / iris.z) * smoothstep(0., 0.25, uRegionEyeOpen);
      lidShadow = 0.68 * contact * uScleraStrength;
      if (uNatural && p.y >= rim.y) {
        float lash = 1. - smoothstep(0., 0.115, (p.y - rim.y) / iris.z);
        lidShadow = max(lidShadow, 0.76 * lash * smoothstep(0., 0.4, (rim.y - rim.x) / iris.z));
      }
      if (clearance <= 0.) return vec4(0.);
      float visible = smoothstep(0., 0.018, clearance);
      float y = p.y + p.w * (1. - uRegionEyeOpen);
      vec2 irisPoint = vec2(eyeX, (y - iris.y) / iris.z);
      // Feather the limbus inside the texture, keeping its midpoint at 0.96 radii.
      float disk = 1. - smoothstep(0.88, 1.04, length(irisPoint));
      vec4 pigment = avatarIrisLayer(0.5 + 0.5 * irisPoint / 1.04, disk * visible);
      if (uScleraStrength > 0.) {
        float white = uScleraStrength * smoothstep(0., 0.15, uRegionEyeOpen);
        float side = smoothstep(1.05, 2.35, abs(eyeX));
        float inner = smoothstep(1.1, 2., leftEye ? eyeX : -eyeX);
        float margin = smoothstep(0., mix(0.025, uScleraEdge.x, side), clearance);
        white *= margin * (1. - uScleraEdge.y * side) * (1. - disk);
        // A continuous curved surface under both lids, including the iris.
        // The portrait frame follows the head, so highlights move as it turns.
        vec2 xy = irisPoint / 2.48;
        vec3 globe = vec3(xy, sqrt(max(0.06, 1. - dot(xy, xy))));
        globeNormal = normalize(normalMatrix * uPortraitNormalToMesh * globe);
        // Keep the corneal reflection continuous through the iris/sclera blend.
        eyeSurface = (margin * (1. - disk) + pigment.a)
          * smoothstep(0.03, 0.25, uRegionEyeOpen) * uScleraStrength;
        vec3 sclera = mix(vec3(0.76, 0.765, 0.74), vec3(0.57, 0.34, 0.31), inner);
        float lower = (p.y - rim.x) / iris.z;
        float upper = (rim.y - p.y) / iris.z;
        sclera *= (0.68 + 0.32 * smoothstep(0., 0.37, lower)) * (1. - 0.32 * side);
        sclera *= 0.73 + 0.27 * smoothstep(0., 0.78, upper * uRegionEyeOpen);
        float alpha = pigment.a + white;
        pigment.rgb = (pigment.rgb * pigment.a + sclera * white) / max(alpha, 0.00001);
        pigment.a = alpha;
      }
      // Occlude specular light too, including on the neural material.
      lidShadow = max(lidShadow, pigment.a * (0.56 * (1. - smoothstep(0., 0.22, (rim.y - p.y) / iris.z))
        + 0.22 * (1. - smoothstep(0., 0.12, (p.y - rim.x) / iris.z))));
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

export function scleraStrength(
  setting: NonNullable<AvatarDisplay["face"]>["iris"], material: AvatarDisplay["material"] | undefined, irisActive: boolean,
) {
  if (setting?.sclera === "white") return 1;
  if (setting?.sclera === "off" || !irisActive || !setting) return 0;
  // Preserve the legacy compensation for skin painted over the eyeball.
  return material === "color" || material === "texture" ? MathUtils.smoothstep(setting.strength, 0, 0.7) : 0;
}

function regionUniforms() {
  return {
    mode: { value: 0 },
    strength: { value: 0 },
    color: { value: new Color() },
    map: { value: null as Texture | null },
  };
}

export function createAvatarFaceMaterial(
  support: AvatarFaceSupport, fit: AvatarFaceRegionFit | undefined, neural: Material, nativeFlipY: boolean,
) {
  const iris = regionUniforms();
  const lips = regionUniforms();
  const eyeOpen = { value: 1 };
  const uniforms = {
    uRegionIrisMode: iris.mode, uRegionIrisStrength: iris.strength, uRegionIrisColor: iris.color, uRegionIrisMap: iris.map,
    uRegionLipMode: lips.mode, uRegionLipStrength: lips.strength, uRegionLipColor: lips.color, uRegionLipMap: lips.map,
    uRegionEyeOpen: eyeOpen,
    uNatural: { value: false },
    uScleraStrength: { value: 0 },
    uScleraEdge: { value: new Vector2(...(fit?.sclera ?? [])) },
    uOuterDepth: { value: fit?.outerDepth ?? 0 },
    uPortraitNormalToMesh: { value: fit?.portraitNormalToMesh },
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
    target.mode.value = settings?.mode === "color" ? 1 : 0;
    if (settings?.mode === "texture" && image) {
      target.mode.value = region === "iris" && settings.irisPreset ? 3 : 2;
    }
    if (target.mode.value === 1 && settings) target.color.value.set(settings.color);
  }

  function paintable(base: Material | undefined): base is Paintable {
    return base instanceof MeshBasicMaterial || base instanceof MeshStandardMaterial || base instanceof MeshPhongMaterial;
  }

  function update(face: AvatarDisplay["face"], openness: number, base?: Material, mode?: AvatarDisplay["material"]) {
    updateRegion("iris", iris, face);
    updateRegion("lips", lips, face);
    eyeOpen.value = openness;
    uniforms.uNatural.value = mode === "natural" && !!fit;
    uniforms.uScleraStrength.value = support.sclera ? scleraStrength(face?.iris, mode, iris.mode.value !== 0) : 0;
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
    return uniforms.uNatural.value || uniforms.uScleraStrength.value > 0 || (iris.mode.value !== 0 && iris.strength.value > 0)
      || (lips.mode.value !== 0 && lips.strength.value > 0);
  }

  function cloneBase(base: Paintable, mapping: Mapping) {
    const painted = base.clone();
    const isProjected = mapping === "projected";
    let define = "";
    if (isProjected) define = "#define AVATAR_PROJECTED_REGIONS\n";
    if (mapping === "iris") define = "#define AVATAR_NATIVE_IRIS\n";
    const attribute = isProjected ? `attribute vec4 ${avatarFaceRegionAttribute};\n` : "";
    // Face maps share one flipped upload. Adapt native glTF UVs before atlas sampling.
    const nativeCoordinates = nativeFlipY ? "vec4(uv, 0., 0.)" : "vec4(uv.x, 1. - uv.y, 0., 0.)";
    const coordinates = isProjected ? avatarFaceRegionAttribute : nativeCoordinates;
    const isNeural = base === neural;

    painted.customProgramCacheKey = () => `${base.customProgramCacheKey()}-avatar-face-v2-${mapping}-${nativeFlipY}`;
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
        #ifdef AVATAR_PROJECTED_REGIONS
          if (uNatural) diffuseColor.rgb = complexion(diffuseColor.rgb);
        #endif
        vec4 avatarPaint = avatarFaceLayer();
        ${isNeural ? "if (uSurface == 0)" : ""}
        diffuseColor.rgb = mix(diffuseColor.rgb, avatarPaint.rgb, avatarPaint.a);`,
      );
      if (isProjected && base instanceof MeshStandardMaterial) {
        shader.fragmentShader = shader.fragmentShader.replace("#include <normal_fragment_maps>", `
          #include <normal_fragment_maps>
          if (eyeSurface > 0.) {
            normal = normalize(mix(normal, globeNormal, eyeSurface * 0.95));
            roughnessFactor = mix(roughnessFactor, 0.21, eyeSurface);
            metalnessFactor *= 1. - eyeSurface;
          }`);
      }
      if (isNeural) {
        // Portrait effects can supply their own outgoing light independently
        // of the material's diffuse color, so carry the finish into that light.
        shader.fragmentShader = shader.fragmentShader.replace("#include <opaque_fragment>", `
          // Store the two coefficients of the painted finish separately. Its
          // luminance clamp must still run after the moving light and tint.
          if (uCachePass == 6) {
            outgoingLight = avatarPaint.rgb * avatarPaint.a * ${isProjected ? "(1. - lidShadow)" : "1."};
          } else if (portraitWeight) {
            outgoingLight.z = (1. - 0.35 * avatarPaint.a) * ${isProjected ? "(1. - lidShadow)" : "1."};
          } else if (uSurface != 0 && uCachePass == 0) {
            float faceLight = 0.21 + min(0.65, dot(outgoingLight, vec3(0.2126, 0.7152, 0.0722)));
            outgoingLight = mix(outgoingLight, outgoingLight * 0.65 + avatarPaint.rgb * faceLight, avatarPaint.a);
          }
          #include <opaque_fragment>`);
      }
      if (isProjected) {
        shader.fragmentShader = shader.fragmentShader.replace("#include <opaque_fragment>", `
          ${isNeural ? "if (uCachePass < 3)" : ""} outgoingLight *= 1. - lidShadow;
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
