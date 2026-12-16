// All markings use the normalized rest pose so they move with the face.
export const hologramSurface = `
{
  vec3 p = avatarFace(vAvatarSurface);
  float x = abs(p.x);
  vec2 face = vec2(x, p.y);
  float front = smoothstep(0.10, 0.45, p.z);
  float pixel = clamp(length(fwidth(p.xy)), 0.002, 0.013);
  vec3 blue = vec3(0.075, 0.29, 0.94);
  vec3 ice = mix(vec3(0.24, 0.62, 1.0), uTint, 0.06);
  float energy = (0.12 + 1.05 * uGlow) * (0.88 + 0.18 * uActivity);
  vec3 delta = p - avatarFace(uOrigin);
  float axis = uVertical ? p.y : p.x;
  float travel = uHasOrigin ? length(delta * (uVertical ? vec3(1.6, 1., 1.) : vec3(1., 1.6, 1.))) : axis;
  float focus = uHasOrigin ? 1.0 - smoothstep(0.02, mix(0.92, 0.3, uGradation), travel) : 0.0;
  float wave = pow(0.5 + 0.5 * cos(10.0 * travel - uSweepTime), 8.0);
  float scan = energy * (0.72 + wave * 0.45 + 2.4 * focus);

  // The grazing light picks out the jaw, temples and folds of the face.
  float grazing = 1.0 - clamp(dot(normalize(vViewPosition), normal), 0.0, 1.0);
  float side = smoothstep(0.43, 0.64, x);
  float jawLimit = 1.0 - smoothstep(0.9, 1.08, -p.y);
  float jaw = smoothstep(0.46, 0.9, -p.y) * smoothstep(0.16, 0.5, p.z) * jawLimit;
  float outline = max(side, jaw);
  float rim = pow(grazing, 4.1);
  float grain = avatarHash(floor(p * 325.0));
  float relief = max(0.0, -normal.y);
  float streak = 0.5 + 0.5 * sin(114.0 * p.y + sin(53.0 * p.x) + 2.5 * grain);
  float edgeMask = mix(0.18, 1.0, smoothstep(0.0, 0.32, p.z));
  vec3 light = vec3(0.0025, 0.0034, 0.010) * (0.52 + grain * 0.96);
  light += blue * (0.007 * relief + 0.014 * grazing + 0.045 * side * side);
  if (uDetailStrength > 0.0) light = vec3(0.);
  light += energy * edgeMask * (ice * (0.11 + 1.38 * outline) * rim
    + blue * outline * (0.07 * grazing + 0.22 * grazing * grazing)) * (0.61 + 0.43 * streak);
  float jawBand = smoothstep(0.30, 0.74, -p.y) * smoothstep(0.08, 0.42, p.z) * jawLimit;
  light += energy * jawBand * ice * (2.9 * rim + 0.52 * pow(relief, 8.0));

  // A warped wire grid wraps over the brow and cheek. The brightest patch is
  // offset to the viewer's left, with broken horizontal data lines opposite it.
  vec2 eye = avatarEye(p, 0.085);
  float orbit = exp(-dot(eye * vec2(18., 36.), eye)) * front;
  vec2 uv = vec2(atan(p.x, p.z + 0.06) * 0.73, p.y);
  uv.y += 0.065 * (p.z - 0.6) - 0.24 * orbit * eye.y;
  uv.x += 0.022 * sin(6.0 * p.y + 2.0 * p.z);
  vec2 grid = uv * vec2(13.0, 14.5);
  vec2 cell = abs(fract(grid + 0.5) - 0.5);
  vec2 width = clamp(fwidth(grid), vec2(0.012), vec2(0.19));
  vec2 wire = 1.0 - smoothstep(vec2(0.0), width, cell);
  float seed = avatarHash(vec3(floor(grid + 0.5), 1.0));
  float left = 1.0 - smoothstep(-0.41, 0.06, p.x);
  float fade = mix(1.0, 0.1 + 1.5 * left, uGradation);
  float field = (0.10 + 0.9 * front) * (0.2 + 0.8 * smoothstep(-0.52, -0.02, p.y));
  float dots = 1.0 - smoothstep(0.0, 1.45, length(cell / width));
  float dash = step(0.65, fract(grid.x * 5.0)) * step(0.65, seed);
  light += scan * uDensity * (field * fade + focus) * (
    ice * (0.028 * wire.x + 0.033 * wire.y + 0.24 * dash * wire.y)
    + ice * dots * (0.055 + 0.68 * pow(seed, 5.0)));
  float bits = step(0.72, avatarHash(vec3(floor(uv * vec2(115., 59.)), 3.0)));
  float packets = pow(0.5 + 0.5 * cos(uv.y * 365.0), 6.0) * bits;
  light += ice * uDensity * scan * packets * (0.009 + 0.48 * side + 0.15 * orbit) * front;
  light += ice * scan * focus * (0.08 + 1.6 * exp(-850.0 * travel * travel));

  // Thin mirrored circuit paths follow the temples, cheek plates and chin.
  const vec4 paths[] = vec4[](
    vec4(0.50, 0.80, 0.49, 0.55), vec4(0.49, 0.55, 0.56, 0.40),
    vec4(0.56, 0.40, 0.60, 0.00), vec4(0.60, 0.00, 0.43, -0.29),
    vec4(0.43, -0.29, 0.39, -0.50), vec4(0.39, -0.50, 0.31, -0.53),
    vec4(0.048, -0.74, 0.13, -0.74), vec4(0.13, -0.74, 0.20, -0.81),
    vec4(0.20, -0.81, 0.33, -0.67), vec4(0.33, -0.67, 0.45, -0.62),
    vec4(0.34, 0.74, 0.34, 0.48), vec4(0.34, 0.48, 0.43, 0.39),
    vec4(0.17, -0.23, 0.27, -0.23), vec4(0.27, -0.23, 0.36, -0.13),
    vec4(0.36, -0.13, 0.49, -0.13), vec4(0.42, -0.08, 0.50, -0.08),
    vec4(0.50, -0.08, 0.54, -0.04), vec4(0.54, -0.04, 0.58, -0.04)
  );
  float trace = 0.0;
  for (int i = 0; i < paths.length(); ++i) {
    vec2 start = paths[i].xy;
    vec2 span = paths[i].zw - start;
    vec2 rel = face - start;
    float t = clamp(dot(rel, span) / dot(span, span), 0.0, 1.0);
    float dist = length(rel - t * span);
    float power = i < 5 ? 1.60 : (i < 10 ? 0.49 : 0.18);
    if (i >= 12) power *= p.x > 0.0 ? 1.0 : 0.14;
    float line = 1.0 - smoothstep(0.0007, pixel + 0.001, dist);
    trace = max(trace, power * (line + 0.075 * exp(-90.0 * dist)) * (0.65 + 0.57 * streak));
  }
  light += ice * scan * trace * smoothstep(0.1, 0.30, p.z);
  float flare = pow(0.5 + 0.5 * cos(46.0 * p.y - uSweepTime + 4.0 * p.x), 14.0);
  light += ice * scan * side * front * flare * (0.2 * trace + 1.3 * packets);

  // Dark irises under a bright upper lid, fine lashes and translucent brows.
  float eyeX = eye.x / 0.157;
  float arch = max(0.0, 1.0 - eyeX * eyeX);
  float lid = eye.y - 0.064 * arch;
  float lower = eye.y + 0.052 * arch;
  float socket = (1.0 - smoothstep(0.93, 1.32, abs(eyeX))) * front;
  float aperture = smoothstep(-0.009, 0.003, lower) * (1.0 - smoothstep(-0.005, 0.005, lid));
  vec2 opticCenter = avatarIris(p, eye);
  float iris = length(opticCenter);
  float lashes = pow(max(0.0, cos(310.0 * eye.x - 125.0 * lid + 2.0 * grain)), 5.0);
  float brow = eye.y - 0.145 - 0.033 * sin(12.0 * eye.x);
  float hair = pow(0.5 + 0.5 * sin(320.0 * eye.x - 340.0 * brow + 5.0 * grain), 3.0);
  light *= 1.0 - socket * aperture * 0.75;
  light += socket * energy * (
    ice * (0.86 * exp(-245.0 * abs(lid)) + 0.091 * exp(-145.0 * abs(lower))
      + 0.26 * lashes * exp(-67.0 * abs(lid - 0.014)) + 0.11 * lashes * exp(-65.0 * abs(lower + 0.014)))
    + blue * (0.086 * exp(-40.0 * abs(lid)) + 0.18 * hair * exp(-800.0 * brow * brow)));
  light += ice * front * energy * orbit * (
    0.17 * exp(-230.0 * abs(lid - 0.024)) + 0.07 * exp(-260.0 * abs(lower + 0.020)));
  vec2 reflection = opticCenter + vec2(0.016, -0.012);
  light += ice * socket * aperture * uEyeOpen * (
    0.05 * exp(-245.0 * abs(iris - 0.05)) + 0.42 * exp(-18000.0 * dot(reflection, reflection)));

  // Underside illumination catches the real nostril and lip geometry.
  float nose = (1.0 - smoothstep(0.12, 0.19, x)) * exp(-85.0 * pow(abs(p.y + 0.21), 2.0));
  float mouth = (1.0 - smoothstep(0.22, 0.32, x)) * exp(-135.0 * pow(abs(p.y + 0.51), 2.0));
  float nostril = p.y + 0.27 - 0.048 * smoothstep(0.0, 0.084, x) + 0.035 * smoothstep(0.09, 0.14, x);
  float wing = length((face - vec2(0.117, -0.201)) * vec2(1.0, 0.95)) - 0.053;
  float noseLine = exp(-175.0 * abs(nostril)) * (1.0 - smoothstep(0.101, 0.139, x))
    + 0.57 * exp(-185.0 * abs(wing)) * smoothstep(0.117, 0.16, x);
  float cupid = p.y + 0.491 - 0.017 * smoothstep(0.0, 0.09, x) + 0.032 * smoothstep(0.09, 0.26, x);
  float lipLine = exp(-182.0 * abs(cupid)) * (1.0 - smoothstep(0.195, 0.259, x));
  light += front * energy * (ice * (pow(relief, 9.0) * (nose * 0.95 + mouth * 0.41)
    + 0.95 * noseLine + 0.45 * lipLine)
    + blue * (nose + mouth) * (0.034 + 0.13 * relief)) * (0.67 + 0.65 * grain);
  vec3 fleck = p * 123.0;
  float dust = pow(avatarHash(floor(fleck)), 18.0) * exp(-13.0 * dot(fract(fleck) - 0.5, fract(fleck) - 0.5));
  light += scan * ice * uDensity * dust * (0.13 + side * 1.8 + 0.5 * focus);
  outgoingLight = light;
}
`;
