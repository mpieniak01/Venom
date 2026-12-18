import type { OrbitControls } from "three/addons/controls/OrbitControls.js";
import type { AvatarView } from "@/lib/avatar/model-library";
import { Float32BufferAttribute, MathUtils, Matrix3, Matrix4, Vector2, Vector3, Vector4, type Mesh } from "three";

// Dimensions in the centered 2.2-unit rest pose, facing the viewer.
// The vertex count and aspect ratios identify the mesh independently of its
// filename, display name, file units and the currently selected camera view.
const profiles = [
  {
    name: "Mira", vertices: 44439, width: 0.671715, depth: 0.78212, front: "+X",
    center: -0.003, eyeX: 0.278, eyeY: 0.305, eyeZ: 0.571,
    halfWidth: 0.129, height: 0.089, slope: 0.09, cornerDrop: 0.017,
    noseY: -0.049, lipX: 0.001, lipY: -0.237, halfMouth: 0.195, chinY: -0.559,
    lipOffsets: [-12, -8, 0, 4, 0, -3, 0, 2, -4, -12, -12],
  },
  {
    name: "Vega", vertices: 41016, width: 0.63361, depth: 0.7489, front: "+X",
    center: 0.010, eyeX: 0.260, eyeY: 0.291, eyeZ: 0.622,
    halfWidth: 0.136, height: 0.087, slope: 0.16, cornerDrop: 0.023,
    noseY: -0.096, lipX: 0.009, lipY: -0.272, halfMouth: 0.194, chinY: -0.543,
    lipOffsets: [-8, 0, 4, 4, 0, -4, 0, 4, 1, -4, -9],
  },
  {
    name: "Tutankhamun", vertices: 70506, width: 0.8212, depth: 0.82413, front: "+X",
    center: -0.006, eyeX: 0.185, eyeY: 0.483, eyeZ: 0.484,
    halfWidth: 0.098, height: 0.059, slope: 0.10, cornerDrop: 0.006,
    noseY: 0.285, lipX: 0.014, lipY: 0.159, halfMouth: 0.135, chinY: -0.023,
    lipOffsets: [-6, 0, 5, 7, 2, 3, 7, 3, -3, -11, -13],
  },
  {
    name: "Tripo OBJ", vertices: 46404, width: 0.61787, depth: 0.73395, front: "+Z",
    center: 0.004, eyeX: 0.238, eyeY: 0.153, eyeZ: 0.550,
    halfWidth: 0.125, height: 0.081, slope: 0.15, cornerDrop: 0.005,
    noseY: -0.175, lipX: 0.003, lipY: -0.357, halfMouth: 0.177, chinY: -0.661,
    lipOffsets: [-14, -14, 0, 11, 0, -9, 4, 5, -4, -14, -12],
  },
  {
    name: "Tripo P2", vertices: 46401, width: 0.75085, depth: 0.85540, front: "+X",
    center: 0, eyeX: 0.316, eyeY: 0.159, eyeZ: 0.61,
    halfWidth: 0.157, height: 0.116, slope: 0.085, cornerDrop: 0,
    noseY: -0.27, lipX: 0, lipY: -0.502, halfMouth: 0.294, chinY: -0.9,
    lipOffsets: [-19, -8, 0, 16, 14, 0, 14, 15, 3, -8, -19],
  },
] as const;

export type AvatarFaceProfile = typeof profiles[number];

export function avatarFaceProfile(size: Vector3, vertices: number) {
  return profiles.find(({ width, depth, front, vertices: count }) =>
    count === vertices && Math.abs((front === "+X" ? size.z : size.x) / size.y - width) < 0.0002
    && Math.abs((front === "+X" ? size.x : size.z) / size.y - depth) < 0.0002);
}

// Sampled offsets in thousandths of a portrait unit from left corner to right.
export function avatarLipSeam(x: number, face: {
  lipX: number; lipY: number; halfMouth: number; lipOffsets: readonly number[];
}) {
  const { lipX, lipY, halfMouth, lipOffsets } = face;
  const sample = MathUtils.clamp((x - lipX) / halfMouth + 1, 0, 2) * (lipOffsets.length - 1) / 2;
  const i = Math.min(Math.floor(sample), lipOffsets.length - 2);
  // Follow the measured bow with a cubic tangent at each sample. Keep the
  // interpolated crease within the two observations, especially at the tips.
  const a = lipOffsets[i], b = lipOffsets[i + 1];
  const start = (b - lipOffsets[Math.max(0, i - 1)]) / 2;
  const end = (lipOffsets[Math.min(lipOffsets.length - 1, i + 2)] - a) / 2;
  const t = sample - i;
  const curve = MathUtils.lerp(a, b, t * t * (3 - 2 * t)) + t * (1 - t) * ((1 - t) * start - t * end);
  return lipY + MathUtils.clamp(curve, Math.min(a, b), Math.max(a, b)) / 1000;
}

export function fitAvatarFace(size: Vector3, vertices: number) {
  const profile = avatarFaceProfile(size, vertices);
  if (!profile || profile.name === "Tripo P2") return undefined;
  const { center, eyeX, eyeY, eyeZ, lipX, lipY, noseY, chinY } = profile;
  // Align both pupils and the lip seam to the original Tripo P2 shader space.
  const sx = 0.316 / eyeX;
  const sy = 0.659 / (eyeY - lipY);
  const skew = sx * (lipX - center) / (eyeY - lipY);
  const transform = new Matrix4().set(
    sx, skew, 0, -sx * center - skew * eyeY,
    0, sy, 0, 0.159 - sy * eyeY,
    0, 0, 0.61 / eyeZ, 0,
    0, 0, 0, 1,
  );
  const eye = new Vector4(0.157 / (sx * profile.halfWidth), 0.116 / (sy * profile.height),
    profile.slope * sy / sx, profile.cornerDrop * sy);
  const shape = new Vector4(0.159 + sy * (noseY - eyeY), 0.159 + sy * (chinY - eyeY),
    0.235 / (sx * profile.halfMouth), sx / sy);
  return { name: profile.name, front: profile.front, transform, eye, shape, eyeX, eyeY, eyeZ };
}

// Keep the eye line in the upper third, even for busts where the head takes
// up only a fraction of the mesh. The camera looks slightly down at the origin.
export function portraitFraming(face: NonNullable<ReturnType<typeof fitAvatarFace>>,
  zoom: number, distance: number, fov: number, fit: number) {
  const scale = 1 + (zoom + Math.min(0.5, Math.max(0, 0.27 / face.eyeX - 1))) * fit;
  const elevation = face.eyeY - cameraPitch * face.eyeZ;
  const span = 2 * (distance - face.eyeZ) * Math.tan(fov * Math.PI / 360);
  const top = (0.15 + 0.06 * zoom - scale * elevation / span) * fit;
  return { scale, top };
}

export const cameraPitch = 0.034;

const minDistanceScale = 0.6;
const maxDistanceScale = 2;

// Keep the user's framing relative to the preset, even in a narrower chat tile.
export function avatarDistanceScale(controls: OrbitControls, radius: number) {
  return MathUtils.clamp(controls.getDistance() / radius, minDistanceScale, maxDistanceScale);
}

export function avatarCameraRadius(controls: OrbitControls, radius: number, scale = 1) {
  controls.minDistance = radius * minDistanceScale;
  controls.maxDistance = radius * maxDistanceScale;
  return radius * MathUtils.clamp(scale, minDistanceScale, maxDistanceScale);
}

export function readAvatarView(controls: OrbitControls, radius: number): AvatarView {
  const { x, z } = controls.object.position;
  // OrbitControls can retain an unwrapped azimuth for one frame after a drag.
  return { azimuth: Math.atan2(x, z), polar: controls.getPolarAngle(),
    distanceScale: Number(avatarDistanceScale(controls, radius).toFixed(5)) };
}

export function applyAvatarView(controls: OrbitControls, radius: number, yaw: number, view?: AvatarView) {
  // Flush any remaining drag inertia before resetting or loading another profile.
  const damping = controls.enableDamping;
  controls.enableDamping = false;
  controls.update();
  controls.enableDamping = damping;
  controls.object.position.setFromSphericalCoords(
    avatarCameraRadius(controls, radius, view?.distanceScale),
    view?.polar ?? Math.atan2(1, cameraPitch), view?.azimuth ?? yaw,
  );
  controls.update();
}

export const faceShader = `
  uniform mat4 uFaceTransform;
  uniform vec4 uFaceShape, uEyeShape;
  vec3 avatarFace(vec3 position) {
    if (uFaceShape.w == 0.0) return position;
    vec3 p = (uFaceTransform * vec4(position, 1.)).xyz;
    // Smooth corrections vanish at the eyes and lip seam. Keep the grid
    // continuous across the nose and taper the width adjustment at the cheeks.
    float nose = smoothstep(-0.5, uFaceShape.x, p.y) * (1. - smoothstep(uFaceShape.x, 0.159, p.y));
    float chin = 1. - smoothstep(uFaceShape.y, -0.5, p.y);
    p.y += (-0.27 - uFaceShape.x) * nose + (-0.90 - uFaceShape.y) * chin;
    float lips = (1. - smoothstep(0.0, 0.21, abs(p.y + 0.5))) * (1. - smoothstep(0.24, 0.44, abs(p.x)));
    p.x *= mix(1., uFaceShape.z, lips);
    return p;
  }
  vec2 avatarEye(vec3 p, float slope) {
    vec2 eye = vec2(abs(p.x) - 0.316, p.y - 0.159);
    if (uFaceShape.w == 0.0) return vec2(eye.x, eye.y - slope * eye.x);
    float corner = smoothstep(0., 0.157, abs(eye.x) * uEyeShape.x);
    eye.y += uEyeShape.w * corner - uEyeShape.z * eye.x;
    return eye * uEyeShape.xy;
  }
  // Only the lids follow the canthus slope. Cancel the nonuniform face
  // scaling for the circular iris. A zero ratio selects the original shader.
  vec2 avatarIris(vec3 p, vec2 eye) {
    if (uFaceShape.w == 0.0) return eye;
    return vec2(eye.x, (p.y - 0.159) * uFaceShape.w * uEyeShape.x);
  }
`;

type EyeFit = readonly [x: number, y: number, radius: number, z: number];
type Contour = readonly [
  number, number, number, number, number, number, number,
  number, number, number, number, number, number, number,
  number, number, number, number, number, number, number,
];

type RegionFit = {
  left: EyeFit;
  right: EyeFit;
  lidOrigin: number;
  // Width of the feather at the lid (iris radii), opacity loss at the corners.
  sclera: readonly [feather: number, cornerFade: number];
  outerDepth?: number;
  leftUpper: Contour;
  leftLower: Contour;
  rightUpper: Contour;
  rightLower: Contour;
  upperLip: Contour;
  lowerLip: Contour;
};

// Frontal rest-mesh sections, in thousandths of a portrait unit. Follow the
// inner lid rims at quarter-radius intervals and the outer vermilion border
// from corner to corner. Left and right refer to the viewer's perspective.
const regions: Record<AvatarFaceProfile["name"], RegionFit> = {
  "Tripo P2": {
    sclera: [0.11, 0.58],
    left: [-0.316, 0.163, 0.066, 0.611], right: [0.304, 0.168, 0.066, 0.619], lidOrigin: 0.160,
    leftUpper: [0, 0, 0, 14, 24, 31, 38, 46, 51, 54, 54, 52, 48, 41, 32, 21, 8, -9, -18, -18, -18],
    leftLower: [0, 0, 0, -18, -28, -35, -39, -43, -45, -46, -46, -45, -43, -41, -38, -35, -31, -26, -18, -18, -18],
    rightUpper: [-16, -16, -16, -16, 5, 21, 34, 46, 53, 60, 63, 66, 67, 65, 59, 49, 38, 21, 6, 6, 6],
    rightLower: [-16, -16, -16, -16, -28, -31, -34, -37, -41, -43, -44, -43, -42, -39, -34, -28, -22, -12, 6, 6, 6],
    upperLip: [7, 18, 21, 30, 53, 76, 94, 110, 122, 114, 104, 115, 122, 108, 92, 72, 50, 28, 18, 16, 7],
    lowerLip: [7, 0, -4, -14, -32, -55, -78, -91, -98, -101, -102, -101, -99, -92, -78, -56, -32, -13, -3, 1, 7],
  },
  Mira: {
    sclera: [0.075, 0.29],
    left: [-0.277, 0.309, 0.053, 0.571], right: [0.263, 0.311, 0.054, 0.575], lidOrigin: 0.305,
    leftUpper: [0, 11, 23, 32, 38, 42, 45, 47, 47, 47, 46, 44, 42, 38, 33, 27, 18, 8, -5, -11, -11],
    leftLower: [0, -9, -16, -23, -29, -33, -35, -38, -38, -39, -39, -38, -37, -35, -32, -30, -28, -26, -22, -11, -11],
    rightUpper: [-17, -17, -10, 8, 19, 29, 35, 40, 45, 47, 48, 48, 48, 45, 42, 38, 35, 30, 20, 8, 0],
    rightLower: [-17, -17, -25, -29, -32, -34, -36, -38, -39, -40, -41, -40, -39, -38, -35, -31, -29, -25, -17, -7, 0],
    upperLip: [-12, 4, 24, 42, 58, 71, 80, 84, 80, 71, 70, 77, 82, 81, 72, 58, 43, 25, 9, -5, -12],
    lowerLip: [-12, -24, -38, -52, -66, -79, -89, -97, -101, -103, -103, -102, -97, -90, -80, -68, -54, -38, -24, -15, -12],
  },
  Vega: {
    outerDepth: 1.4,
    sclera: [0.045, 0.10],
    left: [-0.249, 0.297, 0.049, 0.621], right: [0.247, 0.298, 0.051, 0.628], lidOrigin: 0.291,
    leftUpper: [0, 11, 20, 27, 32, 36, 39, 41, 44, 45, 45, 44, 40, 36, 29, 21, 9, -5, -19, -35, -35],
    leftLower: [0, -10, -17, -22, -25, -28, -30, -34, -35, -36, -36, -36, -35, -34, -34, -34, -34, -34, -34, -35, -35],
    rightUpper: [-34, -34, -23, -10, 4, 19, 29, 37, 42, 45, 46, 46, 46, 44, 42, 40, 36, 32, 25, 14, 0],
    rightLower: [-34, -34, -31, -30, -30, -31, -34, -35, -36, -37, -37, -37, -36, -34, -32, -29, -25, -21, -16, -9, 0],
    upperLip: [-8, 8, 24, 38, 53, 63, 69, 71, 67, 58, 52, 59, 66, 71, 69, 61, 51, 39, 22, 6, -9],
    lowerLip: [-8, -15, -33, -46, -60, -72, -80, -85, -88, -89, -89, -88, -87, -83, -79, -71, -59, -44, -30, -15, -9],
  },
  Tutankhamun: {
    sclera: [0.062, 0.22],
    left: [-0.174, 0.486, 0.039, 0.486], right: [0.163, 0.487, 0.040, 0.491], lidOrigin: 0.483,
    leftUpper: [-8, -8, 1, 10, 18, 24, 28, 32, 33, 34, 33, 31, 28, 24, 18, 12, 1, -12, -12, -12, -12],
    leftLower: [-8, -8, -12, -15, -18, -21, -23, -26, -28, -29, -29, -28, -27, -26, -25, -24, -21, -12, -12, -12, -12],
    rightUpper: [-10, -10, -10, -10, -3, 6, 12, 20, 25, 29, 31, 33, 33, 33, 31, 28, 25, 20, 12, 3, -9],
    rightLower: [-10, -10, -10, -10, -20, -24, -26, -27, -29, -30, -30, -31, -31, -30, -29, -26, -24, -20, -16, -13, -9],
    upperLip: [14, 20, 26, 34, 42, 50, 56, 61, 57, 55, 58, 61, 57, 51, 43, 36, 29, 22, 15, 10, -13],
    lowerLip: [-20, -27, -34, -40, -45, -49, -52, -53, -54, -55, -55, -53, -51, -47, -43, -37, -31, -25, -19, -14, -13],
  },
  "Tripo OBJ": {
    sclera: [0.065, 0.26],
    left: [-0.223, 0.158, 0.044, 0.548], right: [0.226, 0.157, 0.045, 0.548], lidOrigin: 0.153,
    leftUpper: [22, 26, 30, 33, 37, 40, 42, 43, 44, 45, 44, 42, 38, 33, 27, 17, 5, -10, -10, -10, -10],
    leftLower: [6, -7, -13, -22, -33, -35, -36, -34, -33, -32, -31, -30, -27, -25, -22, -18, -14, -10, -10, -10, -10],
    rightUpper: [-10, -10, -10, -10, 0, 12, 24, 32, 38, 42, 45, 45, 44, 43, 41, 38, 35, 30, 27, 22, 17],
    rightLower: [-10, -10, -10, -10, -12, -17, -20, -23, -26, -29, -30, -33, -34, -34, -35, -35, -34, -30, -21, -10, 4],
    upperLip: [-14, 0, 15, 30, 46, 63, 76, 86, 79, 70, 67, 74, 86, 84, 74, 61, 48, 33, 15, 0, -12],
    lowerLip: [-14, -26, -43, -57, -70, -79, -85, -89, -90, -91, -91, -90, -89, -85, -78, -70, -57, -42, -29, -16, -12],
  },
};

export const avatarFaceRegionAttribute = "avatarRegionRestPosition";

export function setAvatarFaceRegionCoordinates(mesh: Mesh, profile: AvatarFaceProfile, toPortrait: Matrix4) {
  const positions = mesh.geometry.attributes.position;
  const coordinates = new Float32BufferAttribute(new Float32Array(4 * positions.count), 4);
  const point = new Vector3();
  const blinkIndex = mesh.morphTargetDictionary?.eyeBlink;
  const blink = blinkIndex === undefined ? undefined : mesh.geometry.morphAttributes.position?.[blinkIndex];
  const delta = new Vector3();
  const matrix = toPortrait.elements;
  const vertical = new Vector3(matrix[1], matrix[5], matrix[9]);
  for (let i = 0; i < positions.count; i++) {
    point.fromBufferAttribute(positions, i).applyMatrix4(toPortrait);
    // Both calibrated rigs use relative morph targets. Keep the rest position
    // for the skin mask and the moving surface height for the round iris.
    const blinkY = blink ? delta.fromBufferAttribute(blink, i).dot(vertical) : 0;
    coordinates.setXYZW(i, point.x, point.y, point.z, blinkY);
  }
  mesh.geometry.setAttribute(avatarFaceRegionAttribute, coordinates);
  const fit = regions[profile.name];
  const lids = fit.leftUpper.map((_, i) => new Vector4(
    fit.leftLower[i], fit.leftUpper[i], fit.rightLower[i], fit.rightUpper[i],
  ).multiplyScalar(0.001).addScalar(fit.lidOrigin));
  const lips = fit.upperLip.map((upper, i) => new Vector2(fit.lowerLip[i], upper).multiplyScalar(0.001).addScalar(profile.lipY));
  // Normals transform by inverse transpose. Here we go from portrait back to mesh.
  const portraitNormalToMesh = new Matrix3().setFromMatrix4(toPortrait).transpose();
  return {
    left: fit.left, right: fit.right, lids, lips, sclera: fit.sclera, outerDepth: fit.outerDepth,
    portraitNormalToMesh, mouth: [profile.lipX, profile.halfMouth] as const,
  };
}
export type AvatarFaceRegionFit = ReturnType<typeof setAvatarFaceRegionCoordinates>;

export function namedAvatarFaceRegion(name: string) {
  switch (name.toLowerCase().replaceAll(/[^a-z]/g, "")) {
    case "iris": case "irises": case "leftiris": case "rightiris": case "liris": case "riris":
    case "irisleft": case "irisright": case "irisl": case "irisr":
      return "iris";
    case "lip": case "lips": case "upperlip": case "lowerlip": case "lipupper": case "liplower":
      return "lips";
  }
}
