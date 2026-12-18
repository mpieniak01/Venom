// One display callback for both SVG layers. Keep separate deadlines so the
// 30 Hz spectrum never limits the 36 Hz arcs, even on high-refresh screens.
const layers = new Map<FrameRequestCallback, { period: number; next: number }>();
let frame: number | undefined;

function tick(now: number) {
  for (const [draw, clock] of layers) {
    if (now + 0.5 < clock.next) continue;
    const missed = !clock.next || now - clock.next >= clock.period;
    clock.next = (missed ? now : clock.next) + clock.period;
    draw(now);
  }
  if (layers.size) frame = requestAnimationFrame(tick);
}

export function subscribeOrbFrames(period: number, draw: FrameRequestCallback) {
  layers.set(draw, { period, next: 0 });
  if (frame === undefined) frame = requestAnimationFrame(tick);
  return () => {
    layers.delete(draw);
    if (!layers.size && frame !== undefined) {
      globalThis.cancelAnimationFrame(frame);
      frame = undefined;
    }
  };
}
