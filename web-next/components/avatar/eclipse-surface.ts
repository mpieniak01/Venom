// Injected into MeshStandardMaterial after the final view-space normal is known.
export const eclipseSurface = `
{
  vec3 p = vAvatarSurface;
  float facing = clamp(dot(normal, normalize(vViewPosition)), 0.0, 1.0);
  float grazing = 1.0 - facing;
  float leftKey = max(0.0, dot(normal, normalize(vec3(-1.0, 0.24, 0.04))));
  float underJaw = (1.0 - smoothstep(-0.88, -0.37, p.y))
                 * smoothstep(0.05, 0.8, -normal.y);
  float rim = pow(grazing, 3.4);
  float energy = (0.32 + 0.98 * uGlow) * (0.89 + 0.22 * uActivity);
  vec3 ice = vec3(0.39, 0.76, 1.0);
  vec3 mint = mix(vec3(0.19, 1.0, 0.85), uTint, 0.22);
  float focus = 0.0;
  float fill = 1.0;
  if (uHasOrigin) {
    focus = 1.0 - smoothstep(0.025, mix(0.73, 0.52, uGradation), distance(p, uOrigin));
    fill = 0.32;
  }

  // A narrow key traces the nose, lips and brow. The light under the jaw is softer.
  outgoingLight = uDetailStrength > 0.0 ? vec3(0.) : vec3(0.002, 0.0024, 0.005);
  outgoingLight += energy * ice * (0.032 * pow(leftKey, 3.0)
                  + 0.89 * pow(leftKey, 15.0) + rim * (0.046 + 1.6 * leftKey));
  outgoingLight += energy * mint * underJaw * (0.08 + 1.4 * pow(grazing, 1.6)) * fill;
  // A low bounce light catches the eyelid ridge on forward-facing head models.
  vec3 face = avatarFace(p);
  float brow = (1.0 - smoothstep(0.015, 0.095, abs(face.y - 0.16)))
    * smoothstep(0.09, 0.21, abs(face.x)) * smoothstep(0.33, 0.64, face.z)
    * (1.0 - smoothstep(0.45, 0.57, abs(face.x)));
  outgoingLight += mint * energy * brow * pow(abs(normal.y), 5.0) * 1.8 * fill;

  // Keep the centre of the face in shadow as the model turns.
  float side = smoothstep(0.22, 0.67, abs(p.x));
  float lower = 1.0 - smoothstep(-1.03, -0.51, p.y);
  float axis = uVertical ? p.y : -p.x;
  float falloff = mix(1.0, 1.0 - smoothstep(-0.4, 1.03, axis), uGradation);
  float field = max(max(side, lower), underJaw) * falloff * (1.0 + 1.35 * smoothstep(0.05, 0.7, -p.y));
  field = field * fill + 2.45 * focus;
  float cloud = 0.71 + 0.29 * sin(13.0 * p.y + 5.0 * p.x) * sin(17.0 * p.z - 7.0 * p.y);
  float wave = 0.5 + 0.5 * sin(7.0 * axis - uSweepTime);
  float intensity = field * cloud * energy * (0.8 + (0.2 + 0.36 * uActivity) * wave * wave);
  outgoingLight += mint * uDensity * intensity * (0.012 + 0.055 * rim);

  // Object-anchored, jittered cells give three sizes of stars without UV seams.
  // Widen sub-pixel stars and preserve their energy when zoomed out.
  float footprint = max(length(dFdx(p)), length(dFdy(p)));
  for (int layer = 0; layer < 3; ++layer) {
    float scale = layer == 0 ? 26.0 : (layer == 1 ? 64.0 : 151.0);
    vec3 grid = p * scale;
    vec3 cell = floor(grid);
    float seed = avatarHash(cell);
    vec3 offset = vec3(seed, avatarHash(cell + 19.0), avatarHash(cell + 43.0));
    float distanceToStar = length(fract(grid) - mix(vec3(0.26), vec3(0.74), offset));
    float strength = avatarHash(cell + 71.0);
    float radius = mix(0.07, 0.22, strength);
    float width = max(radius, min(0.46, 0.7 * footprint * scale));
    float core = 1.0 - smoothstep(0.0, width, distanceToStar);
    float sparkle = 0.82 + 0.18 * sin(uTime * 2.0 + seed * 6.283185);
    float luminance = core * pow(radius / width, 2.0) * sparkle * step(1.0 - uDensity, seed);
    vec3 star = mix(mint, vec3(0.7, 1.0, 1.0), strength * strength * 0.65);
    outgoingLight += star * luminance * intensity * (0.5 + 6.1 * strength);
  }
}
`;
