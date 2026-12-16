// The star field and irises share the calibrated face space.
export const novaSurface = `
{
  vec3 p = avatarFace(vAvatarSurface);
  float front = smoothstep(0.22, 0.49, p.z);
  vec2 eye = avatarEye(p, 0.075);
  float energy = (0.12 + 1.08 * uGlow) * (0.83 + 0.30 * uActivity);
  vec3 blue = vec3(0.003, 0.115, 1.0);
  vec3 cyan = mix(vec3(0.026, 0.82, 1.0), uTint, 0.13);

  // A warm key and blue grazing light keep the darker lower face legible.
  vec3 viewDir = normalize(vViewPosition);
  vec3 key = normalize(vec3(-0.51, 0.87, 0.24));
  float bronze = max(0.0, dot(normal, key));
  float sheen = pow(max(0.0, dot(normal, normalize(key + viewDir))), 46.0);
  float rim = pow(1.0 - clamp(dot(viewDir, normal), 0.0, 1.0), 3.2);
  float grain = avatarHash(floor(p * 325.0));
  float brow = eye.y - 0.107 - 0.047 * sin(11.0 * eye.x);
  float shade = exp(-680.0 * brow * brow - 40.0 * eye.x * eye.x);
  float socket = exp(-dot(eye * vec2(41., 140.), eye));
  outgoingLight = vec3(0.007, 0.004, 0.004) + vec3(0.025, 0.013, 0.011) * bronze;
  outgoingLight += vec3(0.038, 0.036, 0.032) * sheen;
  outgoingLight += blue * (0.004 * max(normal.x, 0.0) + rim * 0.014 * energy);
  outgoingLight *= (0.8 + 0.4 * grain) * (1.0 - 0.89 * front * max(shade, socket));

  // Relocating the star field leaves the glowing irises attached to the eyes.
  vec3 offset = uHasOrigin ? p - avatarFace(uOrigin) : vec3(p.x, p.y - 0.105, p.z - 0.61);
  float spread = mix(1.45, 0.8, uGradation);
  vec3 field = offset / (uHasOrigin ? vec3(0.39) : vec3(0.59, 0.187, 0.44));
  float mask = exp(-dot(field, field) / (spread * spread));
  if (!uHasOrigin) {
    vec2 bridge = vec2(p.x * 7.2, (p.y + 0.036) * 4.7);
    mask = front * max(mask, 0.79 * exp(-dot(bridge, bridge)));
  }
  float axis = uVertical ? offset.y : offset.x;
  float wave = 0.84 + 0.16 * cos(axis * 17.0 - uSweepTime);
  float intensity = energy * mask * wave;
  float streak = pow(0.5 + 0.5 * sin(178.0 * p.x + 19.0 * p.z + 2.8 * grain), 6.0);
  if (uDetailStrength > 0.0) outgoingLight = vec3(0.);
  outgoingLight += blue * intensity * (0.012 + 0.12 * rim + 0.12 * grain * streak);
  outgoingLight += cyan * intensity * streak * pow(abs(normal.x), 3.0) * 0.24;

  // Three sizes of model-space sparks, with a soft halo around the largest.
  float footprint = max(length(dFdx(p)), length(dFdy(p)));
  for (int layer = 0; layer < 3; ++layer) {
    float scale = layer == 0 ? 13.0 : (layer == 1 ? 30.0 : 88.0);
    vec3 grid = p * scale;
    vec3 cell = floor(grid);
    float seed = avatarHash(cell);
    vec3 jitter = vec3(seed, avatarHash(cell + 17.0), avatarHash(cell + 37.0));
    vec3 delta = fract(grid) - mix(vec3(0.3), vec3(0.7), jitter);
    float strength = avatarHash(cell + 53.0);
    float radius = 0.11 + 0.18 * strength;
    float width = max(radius, min(0.44, 0.68 * footprint * scale));
    float d2 = dot(delta, delta);
    float spark = exp(-2.2 * d2 / (width * width)) * (radius * radius) / (width * width);
    float halo = max(0.0, exp(-33.0 * d2) - 0.05);
    float flicker = 0.68 + 0.32 * sin(2.0 * uTime + seed * 6.283185);
    float light = step(1.0 - uDensity, seed) * intensity * flicker * (0.45 + 6.5 * strength * strength);
    float weight = layer == 2 ? 0.42 : 1.22;
    outgoingLight += weight * light * (mix(blue, cyan, 0.65 * pow(strength, 6.0)) * spark + blue * halo);
  }

  // The almond-shaped aperture follows the blink morph via rest coordinates.
  float aperture = 1.0 - smoothstep(0.76, 1.05, abs(eye.y) / 0.052 + pow(abs(eye.x) / 0.136, 2.0));
  vec2 opticCenter = avatarIris(p, eye);
  float r = length(opticCenter);
  float iris = 1.0 - smoothstep(0.048, 0.061, r);
  float ring = 1.0 - smoothstep(0.001, 0.007, abs(r - 0.042));
  float core = exp(-5600.0 * r * r);
  float pulse = 0.92 + 0.08 * sin(uTime * 2.0);
  float flare = exp(-abs(eye.y) * 120.0 - abs(eye.x) * 5.0);
  float haze = exp(-68.0 * r * r);
  vec2 reflection = opticCenter + vec2(0.014,-0.012);
  float glint = exp(-21000.0 * dot(reflection, reflection));
  float lid = eye.y - 0.057 + 2.85 * eye.x * eye.x;
  float lash = exp(-156.0 * abs(lid)) * (1.0 - smoothstep(0.13, 0.2, abs(eye.x)));
  float lens = aperture * (1.0 - smoothstep(0.011, 0.055, abs(eye.y)));
  outgoingLight *= 1.0 - 0.88 * front * max(lash, socket);
  outgoingLight += front * energy * pulse * uEyeOpen * (
    blue * (0.034 * haze + 0.039 * flare + lens * 0.3 + lash * 0.045)
    + cyan * lens * (0.053 + 0.31 * iris + 0.64 * ring)
    + vec3(0.15, 1.1, 1.4) * core + vec3(1.9) * glint);
}
`;
