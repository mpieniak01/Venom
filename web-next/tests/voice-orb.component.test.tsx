import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { act, cleanup, render, fireEvent } from "@testing-library/react";
import type { OrbEffectsConfig } from "../components/voice/use-orb-effects-config";
import { approachRadius, speechBands } from "../components/voice/orb-frequency-ring";
import { subscribeOrbFrames } from "../components/voice/orb-frames";
import { computeAudioRms } from "../components/voice/use-audio-level";
import { restingRibbon, ribbonKeyframes } from "../components/voice/orb-ribbon";
import { VoiceOrb, type VoiceOrbState } from "../components/voice/voice-orb";

afterEach(() => cleanup());

const ALL_STATES: VoiceOrbState[] = [
  "offline",
  "ready",
  "recording",
  "stt",
  "thinking",
  "tts",
  "complete",
  "error",
];

const METRICS_ENABLED_CONFIG: OrbEffectsConfig = {
  ripple: false,
  blob: false,
  glow: false,
  transitions: false,
  frequencyRing: false,
  coreTexture: false,
  particles: false,
  stateLabel: false,
  orbMetricsBars: true,
  parallaxTilt: false,
  interactiveGlow: false,
  clickShockwave: false,
};

const NO_GLOW_CONFIG: OrbEffectsConfig = {
  ripple: false,
  blob: false,
  glow: false,
  transitions: false,
  frequencyRing: false,
  coreTexture: false,
  particles: false,
  stateLabel: true,
  orbMetricsBars: false,
  parallaxTilt: false,
  interactiveGlow: false,
  clickShockwave: false,
};

const BLOB_ENABLED_CONFIG: OrbEffectsConfig = {
  ripple: false,
  blob: true,
  glow: false,
  transitions: false,
  frequencyRing: false,
  coreTexture: false,
  particles: false,
  stateLabel: false,
  orbMetricsBars: false,
  parallaxTilt: false,
  interactiveGlow: false,
  clickShockwave: false,
};

const PARTICLES_ENABLED_CONFIG: OrbEffectsConfig = {
  ripple: false,
  blob: false,
  glow: false,
  transitions: false,
  frequencyRing: false,
  coreTexture: false,
  particles: true,
  stateLabel: false,
  orbMetricsBars: false,
  parallaxTilt: false,
  interactiveGlow: false,
  clickShockwave: false,
};

describe("VoiceOrb", () => {
  it("shares RMS at 24 Hz across jaw and orb without leaking levels between sources", () => {
    let reads = 0;
    const context = { currentTime: 0 };
    const analyser = {
      context, fftSize: 512,
      getFloatTimeDomainData(buffer: Float32Array) {
        reads++;
        assert.equal(buffer.length, this.fftSize);
        buffer.fill(0.25);
      },
    };
    const read = () => computeAudioRms(analyser as unknown as AnalyserNode);
    for (let ms = 0; ms < 1000; ms++) {
      context.currentTime = ms / 1000;
      if (ms % 48 === 0) assert.equal(read(), 0.25);
      if (ms % 100 === 0 || ms % 100 === 33 || ms % 100 === 67) read();
    }
    assert.equal(reads, 24);
    computeAudioRms({ ...analyser } as unknown as AnalyserNode);
    analyser.fftSize = 2048;
    read();
    assert.equal(reads, 26);
    context.currentTime = 10;
    read();
    read();
    assert.equal(reads, 27);
  });

  it("uses a single animation frame for independent 30 and 36 Hz SVG layers", (t) => {
    let frame: FrameRequestCallback = () => assert.fail("frame missing");
    const request = t.mock.method(globalThis, "requestAnimationFrame", (cb: FrameRequestCallback) => {
      frame = cb;
      return 42;
    });
    const cancel = t.mock.method(globalThis, "cancelAnimationFrame", () => {});
    let spectrum = 0;
    let arcs = 0;
    const stopSpectrum = subscribeOrbFrames(1000 / 30, () => spectrum++);
    const stopArcs = subscribeOrbFrames(1000 / 36, () => arcs++);
    try {
      for (let i = 0; i < 144; i++) frame(i * 1000 / 144);
      assert.deepEqual([spectrum, arcs, request.mock.callCount()], [30, 36, 145]);
      stopSpectrum();
      assert.equal(cancel.mock.callCount(), 0);
      frame(3000);
      frame(3001);
      assert.deepEqual([spectrum, arcs], [30, 37]);
    } finally {
      stopSpectrum();
      stopArcs();
    }
    assert.equal(cancel.mock.callCount(), 1);
  });

  for (const state of ALL_STATES) {
    it(`renders state=${state} without crashing`, () => {
      const { container } = render(
        <VoiceOrb state={state} inputLevel={0} outputLevel={0} />,
      );
      assert.ok(container.firstChild, `VoiceOrb state=${state} should render`);
    });
  }

  it("exposes data-orb-state attribute reflecting active state", () => {
    const { getByRole } = render(
      <VoiceOrb state="recording" inputLevel={0.5} outputLevel={0} />,
    );
    const orb = getByRole("img");
    assert.equal(orb.getAttribute("data-orb-state"), "recording");
  });

  it("overrides state to offline when disabled=true", () => {
    const { getByRole } = render(
      <VoiceOrb state="recording" inputLevel={0.8} outputLevel={0} disabled />,
    );
    assert.equal(getByRole("img").getAttribute("data-orb-state"), "offline");
  });

  it("uses the label prop as aria-label", () => {
    const { getByRole } = render(
      <VoiceOrb state="ready" inputLevel={0} outputLevel={0} label="Gotowy" />,
    );
    assert.equal(getByRole("img").getAttribute("aria-label"), "Gotowy");
  });

  it("does not render metrics bars on idle ready state even when enabled", () => {
    const metricsRef = {
      current: { cpu: 12, gpu: 4, vram: 8, ram: 16 },
    } as const;
    const { container } = render(
      <VoiceOrb
        state="ready"
        inputLevel={0}
        outputLevel={0}
        effectsConfig={METRICS_ENABLED_CONFIG}
        metricsRef={metricsRef as never}
      />,
    );

    assert.equal(container.querySelectorAll("svg").length, 0);
  });

  it("only writes changed SVG attributes while preserving breathing and load ripples", (t) => {
    let frame: FrameRequestCallback = () => assert.fail("Expected a metrics frame");
    t.mock.method(globalThis, "requestAnimationFrame", (callback: FrameRequestCallback) => {
      frame = callback;
      return 42;
    });
    const metricsRef = { current: { cpu: 0, gpu: 0, vram: 0, ram: 0 } };
    const { container } = render(
      <VoiceOrb
        state="tts"
        inputLevel={0}
        outputLevel={0}
        effectsConfig={{ ...METRICS_ENABLED_CONFIG, glassCore: false }}
        metricsRef={metricsRef}
      />,
    );
    const svg = container.querySelector(".voice-metrics");
    assert.ok(svg);
    const observer = new window.MutationObserver(() => {});
    observer.observe(svg, { attributes: true, subtree: true, attributeOldValue: true });
    frame(100);
    observer.takeRecords();
    frame(120.8);
    assert.equal(observer.takeRecords().length, 0);
    frame(127.7);
    const updates = observer.takeRecords();
    observer.disconnect();
    assert.ok(updates.some((change) => change.attributeName === "d"));
    for (const { target, attributeName, oldValue } of updates) {
      assert.ok(attributeName);
      assert.notEqual((target as Element).getAttribute(attributeName), oldValue);
    }

    for (const hz of [144, 60]) {
      const start = hz === 144 ? 1000 : 3000;
      frame(start);
      observer.observe(svg, { attributes: true, subtree: true, attributeFilter: ["d"] });
      let ticks = 0;
      for (let i = 1; i <= hz; i++) {
        frame(start + i * 1000 / hz);
        if (observer.takeRecords().length) ticks++;
      }
      observer.disconnect();
      assert.equal(ticks, 36);
    }

    metricsRef.current.cpu = 100;
    frame(4100);
    const ripple = svg.querySelector('path[stroke-width="2"][opacity="0.650"]');
    assert.ok(ripple && ripple.getAttribute("d"));
    frame(4100 + 1000 * 10 / 12);
    assert.equal(ripple.getAttribute("opacity"), "0.325");
    frame(5800);
    assert.equal(ripple.getAttribute("opacity"), "0");
  });

  it("keeps the ready state visually calm without ambient motion classes", () => {
    const { container } = render(
      <VoiceOrb state="ready" inputLevel={0} outputLevel={0} />,
    );

    assert.ok(!container.innerHTML.includes("animate-pulse-signal"));
    assert.ok(!container.innerHTML.includes("animate-orb-plasma-slow"));
    assert.ok(!container.innerHTML.includes("animate-orb-plasma-fast"));
  });

  it("does not render the blur glow layer when glow=false", () => {
    const { container } = render(
      <VoiceOrb
        state="complete"
        inputLevel={0}
        outputLevel={0}
        effectsConfig={NO_GLOW_CONFIG}
      />,
    );

    assert.ok(!container.innerHTML.includes("blur-2xl"));
  });

  it("renders blob only in thinking state", () => {
    const recording = render(
      <VoiceOrb
        state="recording"
        inputLevel={0}
        outputLevel={0}
        effectsConfig={BLOB_ENABLED_CONFIG}
      />,
    );
    assert.ok(!recording.container.innerHTML.includes("animate-orb-blob"));
    recording.unmount();

    const thinking = render(
      <VoiceOrb
        state="thinking"
        inputLevel={0}
        outputLevel={0}
        effectsConfig={BLOB_ENABLED_CONFIG}
      />,
    );
    assert.ok(thinking.container.innerHTML.includes("animate-orb-blob"));
  });

  it("renders particles only in thinking state", () => {
    const recording = render(
      <VoiceOrb
        state="recording"
        inputLevel={0}
        outputLevel={0}
        effectsConfig={PARTICLES_ENABLED_CONFIG}
      />,
    );
    assert.ok(!recording.container.innerHTML.includes("animate-orb-particle-rise"));
    recording.unmount();

    const tts = render(
      <VoiceOrb
        state="tts"
        inputLevel={0}
        outputLevel={0}
        effectsConfig={PARTICLES_ENABLED_CONFIG}
      />,
    );
    assert.ok(!tts.container.innerHTML.includes("animate-orb-particle-rise"));
    tts.unmount();

    const thinking = render(
      <VoiceOrb
        state="thinking"
        inputLevel={0}
        outputLevel={0}
        effectsConfig={PARTICLES_ENABLED_CONFIG}
      />,
    );
    assert.ok(thinking.container.innerHTML.includes("animate-orb-particle-rise"));
  });

  it("falls back to state name when no label provided", () => {
    const { getByRole } = render(
      <VoiceOrb state="thinking" inputLevel={0} outputLevel={0} />,
    );
    assert.equal(getByRole("img").getAttribute("aria-label"), "thinking");
  });

  describe("inputLevel → core scale (recording state)", () => {
    it("applies scale > 1 when inputLevel > 0 in recording state", () => {
      const { getByTestId } = render(
        <VoiceOrb state="recording" inputLevel={0.5} outputLevel={0} />,
      );
      const core = getByTestId("voice-orb-core");
      const transform = (core as HTMLElement).style.transform;
      const scaleValue = parseFloat(transform.replace("scale(", "").replace(")", ""));
      assert.ok(scaleValue > 1, `expected scale > 1, got ${scaleValue}`);
    });

    it("keeps scale=1 when inputLevel=0 in recording state", () => {
      const { getByTestId } = render(
        <VoiceOrb state="recording" inputLevel={0} outputLevel={0} />,
      );
      const core = getByTestId("voice-orb-core");
      assert.equal((core as HTMLElement).style.transform, "scale(1)");
    });
  });

  describe("outputLevel → core scale (tts state)", () => {
    it("applies scale > 1 when outputLevel > 0 in tts state", () => {
      const { getByTestId } = render(
        <VoiceOrb state="tts" inputLevel={0} outputLevel={0.7} />,
      );
      const core = getByTestId("voice-orb-core");
      const scaleValue = parseFloat(
        (core as HTMLElement).style.transform.replace("scale(", "").replace(")", ""),
      );
      assert.ok(scaleValue > 1, `expected scale > 1, got ${scaleValue}`);
    });

    it("does NOT use outputLevel when state is not tts", () => {
      const { getByTestId } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0.9} />,
      );
      const core = getByTestId("voice-orb-core");
      assert.equal((core as HTMLElement).style.transform, "scale(1)");
    });
  });

  describe("reducedMotion", () => {
    it("keeps scale=1 even with high inputLevel when reducedMotion=true", () => {
      const { getByTestId } = render(
        <VoiceOrb state="recording" inputLevel={1} outputLevel={0} reducedMotion />,
      );
      const core = getByTestId("voice-orb-core");
      assert.equal((core as HTMLElement).style.transform, "scale(1)");
    });

    it("removes ring animation classes when reducedMotion=true", () => {
      const { container } = render(
        <VoiceOrb state="thinking" inputLevel={0} outputLevel={0} reducedMotion />,
      );
      assert.ok(
        !container.innerHTML.includes("animate-orb-thinking"),
        "should not include animate-orb-thinking when reducedMotion=true",
      );
    });
  });

  describe("container dimensions", () => {
    it("sets minHeight on the container for layout stability", () => {
      const { getByRole } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0} />,
      );
      const orb = getByRole("img");
      assert.ok(
        (orb as HTMLElement).style.minHeight,
        "container should have minHeight for layout stability",
      );
    });
  });

  describe("ergonomic enhancements", () => {
    it("applies ambient breath and fluid idle animations in ready state", () => {
      const { container } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0} />,
      );
      assert.ok(container.innerHTML.includes("animate-orb-breath"), "should include animate-orb-breath");
      assert.ok(container.innerHTML.includes("animate-orb-fluid-idle"), "should include animate-orb-fluid-idle");
    });

    it("applies inner plasma gradient in thinking state", () => {
      const { container } = render(
        <VoiceOrb state="thinking" inputLevel={0} outputLevel={0} />,
      );
      assert.ok(container.innerHTML.includes("animate-orb-plasma-gradient"), "should include animate-orb-plasma-gradient");
    });

    it("applies dynamic VAD ring scaling during recording state based on input level", () => {
      const active = render(
        <VoiceOrb state="recording" inputLevel={0.15} outputLevel={0} />,
      );
      assert.ok(active.container.innerHTML.includes("border-emerald-400/60"), "should include border active class");
      assert.ok(active.container.innerHTML.includes("scale-[1.04]"), "should scale VAD ring");
      active.unmount();

      const quiet = render(
        <VoiceOrb state="recording" inputLevel={0} outputLevel={0} />,
      );
      assert.ok(!quiet.container.innerHTML.includes("border-emerald-400/60"), "should not include border active class when quiet");
      assert.ok(quiet.container.innerHTML.includes("scale-100"), "should scale to 100 when quiet");
      quiet.unmount();
    });

    it("respects reducedMotion by disabling ready state animations", () => {
      const { container } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0} reducedMotion />,
      );
      assert.ok(!container.innerHTML.includes("animate-orb-breath"), "should disable breath animation");
      assert.ok(!container.innerHTML.includes("animate-orb-fluid-idle"), "should disable fluid idle animation");
    });

    it("respects reducedMotion by disabling thinking plasma gradient animation", () => {
      const { container } = render(
        <VoiceOrb state="thinking" inputLevel={0} outputLevel={0} reducedMotion />,
      );
      assert.ok(!container.innerHTML.includes("animate-orb-plasma-gradient"));
    });
  });

  describe("PR248A — interactive effects", () => {
    it("registers mouse move and updates CSS variables for tilt when enabled", () => {
      const { getByRole } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0} />
      );
      const orb = getByRole("img");
      const wrapper = orb.firstChild as HTMLElement;

      // Initially --mouse-x and --mouse-y are not set on style
      assert.equal(wrapper.style.getPropertyValue("--mouse-x"), "");

      // Trigger mousemove
      fireEvent.mouseMove(wrapper, { clientX: 100, clientY: 100 });

      // Should have set CSS variables (non-empty string)
      const mx = wrapper.style.getPropertyValue("--mouse-x");
      const my = wrapper.style.getPropertyValue("--mouse-y");
      assert.ok(mx !== "", "should set --mouse-x");
      assert.ok(my !== "", "should set --mouse-y");

      // Trigger mouseleave
      fireEvent.mouseLeave(wrapper);
      assert.equal(wrapper.style.getPropertyValue("--mouse-x"), "0");
      assert.equal(wrapper.style.getPropertyValue("--mouse-y"), "0");
    });

    it("does not track mouse or apply transform in offline state", () => {
      const { getByRole } = render(
        <VoiceOrb state="offline" inputLevel={0} outputLevel={0} />
      );
      const orb = getByRole("img");
      const wrapper = orb.firstChild as HTMLElement;

      fireEvent.mouseMove(wrapper, { clientX: 100, clientY: 100 });
      assert.equal(wrapper.style.getPropertyValue("--mouse-x"), "");
      assert.ok(!wrapper.style.transform.includes("perspective"), "should not have 3D perspective transform");
    });

    it("does not track mouse or apply transform in stt state", () => {
      const { getByRole } = render(
        <VoiceOrb state="stt" inputLevel={0} outputLevel={0} />
      );
      const orb = getByRole("img");
      const wrapper = orb.firstChild as HTMLElement;

      fireEvent.mouseMove(wrapper, { clientX: 100, clientY: 100 });
      assert.equal(wrapper.style.getPropertyValue("--mouse-x"), "");
      assert.ok(!wrapper.style.transform.includes("perspective"), "should not have 3D perspective transform");
    });

    it("falls back to ORB_SIZE when bounding rect dimensions are zero", () => {
      const { getByRole } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0} />
      );
      const orb = getByRole("img");
      const wrapper = orb.firstChild as HTMLElement;
      const originalGetBoundingClientRect = wrapper.getBoundingClientRect.bind(wrapper);

      wrapper.getBoundingClientRect = () =>
        ({
          x: 0,
          y: 0,
          width: 0,
          height: 0,
          top: 0,
          right: 0,
          bottom: 0,
          left: 0,
          toJSON: () => ({}),
        }) as DOMRect;

      fireEvent.mouseMove(wrapper, { clientX: 10, clientY: 10 });
      const mx = wrapper.style.getPropertyValue("--mouse-x");
      const my = wrapper.style.getPropertyValue("--mouse-y");
      assert.ok(mx !== "NaN", "should not set --mouse-x to NaN");
      assert.ok(my !== "NaN", "should not set --mouse-y to NaN");

      wrapper.getBoundingClientRect = originalGetBoundingClientRect;
    });

    it("renders spotlight only when interactiveGlow is enabled and state is not offline", () => {
      const glowConfigEnabled: OrbEffectsConfig = {
        ripple: false, blob: false, glow: false, transitions: false,
        frequencyRing: false, coreTexture: true, particles: false,
        stateLabel: false, orbMetricsBars: false,
        parallaxTilt: false, interactiveGlow: true, clickShockwave: false
      };
      const { container, unmount } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0} effectsConfig={glowConfigEnabled} />
      );
      assert.ok(container.innerHTML.includes("mix-blend-mode: overlay"), "should render spotlight");
      unmount();

      const offline = render(
        <VoiceOrb state="offline" inputLevel={0} outputLevel={0} effectsConfig={glowConfigEnabled} />
      );
      assert.ok(!offline.container.innerHTML.includes("mix-blend-mode: overlay"), "should not render spotlight in offline");
      offline.unmount();
    });

    it("maps pointer, touch and keyboard shockwaves into the unscaled scene", () => {
      const { getByRole, container } = render(<VoiceOrb state="ready" />);
      const button = getByRole("button");
      button.getBoundingClientRect = () => ({ left: 20, top: 40, width: 208, height: 208 }) as DOMRect;

      fireEvent.click(button, { clientX: 72, clientY: 196 });
      fireEvent.touchStart(button, { touches: [{ clientX: 176, clientY: 92 }] });
      fireEvent.keyDown(button, { key: "Enter" });

      const waves = Array.from(container.querySelectorAll<HTMLElement>("[data-shockwave-id]"));
      assert.deepEqual(waves.map(({ style }) => [style.left, style.top]), [
        ["16px", "96px"], ["96px", "16px"], ["56px", "56px"],
      ]);
    });

    it("spawns shockwave on click when clickShockwave is enabled", () => {
      const clickConfigEnabled: OrbEffectsConfig = {
        ripple: false, blob: false, glow: false, transitions: false,
        frequencyRing: false, coreTexture: false, particles: false,
        stateLabel: false, orbMetricsBars: false,
        parallaxTilt: false, interactiveGlow: false, clickShockwave: true
      };
      const { container, getByRole } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0} effectsConfig={clickConfigEnabled} />
      );
      const orb = getByRole("img");
      const wrapper = orb.firstChild as HTMLElement;

      assert.ok(!container.innerHTML.includes("animate-orb-shockwave"), "no shockwave initially");

      fireEvent.click(wrapper, { clientX: 50, clientY: 50 });
      assert.ok(container.innerHTML.includes("animate-orb-shockwave"), "shockwave rendered after click");
    });

    it("hides queued shockwaves when state becomes non-interactive", () => {
      const clickConfigEnabled: OrbEffectsConfig = {
        ripple: false, blob: false, glow: false, transitions: false,
        frequencyRing: false, coreTexture: false, particles: false,
        stateLabel: false, orbMetricsBars: false,
        parallaxTilt: false, interactiveGlow: false, clickShockwave: true
      };
      const { container, getByRole, rerender } = render(
        <VoiceOrb state="ready" inputLevel={0} outputLevel={0} effectsConfig={clickConfigEnabled} />
      );
      const orb = getByRole("img");
      const wrapper = orb.firstChild as HTMLElement;

      fireEvent.click(wrapper, { clientX: 50, clientY: 50 });
      assert.ok(container.innerHTML.includes("animate-orb-shockwave"), "shockwave rendered after click");

      rerender(<VoiceOrb state="offline" inputLevel={0} outputLevel={0} effectsConfig={clickConfigEnabled} />);
      assert.ok(!container.innerHTML.includes("animate-orb-shockwave"), "shockwave hidden in non-interactive state");
    });
  });
});

describe("glass orb", () => {
  it("keeps the last microphone frame through short STT without delaying the status", (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    t.mock.method(globalThis, "requestAnimationFrame", () => 1);
    const cancel = t.mock.method(globalThis, "cancelAnimationFrame", () => {});
    const mic = { current: null };
    const view = (state: VoiceOrbState) => (
      <VoiceOrb state={state} inputLevel={0.25} micAnalyserRef={mic} />
    );
    const { container, rerender } = render(view("ready"));
    rerender(view("recording"));
    act(() => t.mock.timers.tick(100));
    assert.equal(container.querySelector(".animate-orb-flash"), null);
    const layers = ".voice-mic, .voice-ripples, .voice-spectrum, .voice-orbit";
    const nodes = container.querySelectorAll(layers);
    assert.equal(nodes.length, 4);
    const before = cancel.mock.callCount();
    rerender(view("stt"));
    assert.ok(cancel.mock.callCount() > before);
    assert.ok(container.querySelector('[data-orb-state="stt"] [data-listening-tail] .voice-transcription'));
    assert.equal(container.querySelector(".animate-pulse"), null);
    act(() => t.mock.timers.tick(63));
    rerender(view("thinking"));
    act(() => t.mock.timers.tick(386));
    nodes.forEach(node => assert.ok(container.contains(node)));
    act(() => t.mock.timers.tick(1));
    assert.equal(container.querySelector(layers), null);
    act(() => t.mock.timers.tick(113));
    assert.equal(container.querySelector(".voice-transcription"), null);
  });

  it("interrupts the listening fade on renewed recording and respects reduced motion", (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    const view = (state: VoiceOrbState, reducedMotion = false) => (
      <VoiceOrb state={state} inputLevel={0} reducedMotion={reducedMotion} />
    );
    const { container, rerender } = render(view("recording"));
    const orbit = container.querySelector(".voice-orbit");
    rerender(view("stt"));
    rerender(view("recording"));
    act(() => t.mock.timers.tick(500));
    assert.equal(container.querySelector(".voice-orbit"), orbit);
    assert.equal(container.querySelector("[data-listening-tail], .voice-transcription"), null);
    rerender(view("stt", true));
    assert.equal(container.querySelector(".voice-mic, .voice-transcription, .voice-orbit"), null);
  });

  it("fades the last speech frame once across complete and ready", (t) => {
    t.mock.timers.enable({ apis: ["setTimeout"] });
    t.mock.method(globalThis, "requestAnimationFrame", () => 1);
    t.mock.method(globalThis, "cancelAnimationFrame", () => {});
    const config = {
      ...METRICS_ENABLED_CONFIG, glassCore: true, ripple: true, particles: true,
      frequencyRing: true, transitions: true, glow: true,
    };
    const metrics = { current: { cpu: 12, gpu: 4, vram: 8, ram: 16 } };
    const view = (state: VoiceOrbState) => (
      <VoiceOrb state={state} effectsConfig={config} outputLevel={0.4}
        ttsAnalyserRef={{ current: null }} metricsRef={state === "ready" ? undefined : metrics} />
    );
    const { container, rerender } = render(view("tts"));
    const layers = ".voice-ripples, .voice-orbit, .voice-spectrum, .voice-metrics";
    const original = container.querySelectorAll(layers);
    assert.equal(original.length, 4);
    rerender(view("complete"));
    act(() => t.mock.timers.tick(1200));
    rerender(view("ready"));
    act(() => t.mock.timers.tick(1799));
    assert.ok(container.querySelector('[data-orb-state="ready"] [data-fading]'));
    assert.equal(container.querySelector(".animate-orb-burst, .animate-orb-flash"), null);
    original.forEach(node => assert.ok(container.contains(node)));
    act(() => t.mock.timers.tick(1));
    assert.equal(container.querySelector(layers), null);
    assert.ok(container.querySelector("[data-after-speech] .voice-glass-idle"));
    assert.equal(container.querySelector(".animate-orb-breath"), null);
  });

  it("cancels the fade for a new turn and skips it with reduced motion", () => {
    const view = (state: VoiceOrbState, reducedMotion = false) => (
      <VoiceOrb state={state} outputLevel={0} inputLevel={0} reducedMotion={reducedMotion} />
    );
    const { container, rerender } = render(view("tts"));
    rerender(view("ready"));
    assert.ok(container.querySelector(".voice-glass-fading"));
    rerender(view("recording"));
    assert.equal(container.querySelector("[data-after-speech]"), null);
    assert.ok(container.querySelector(".voice-glass-live"));
    rerender(view("tts"));
    rerender(view("complete", true));
    assert.equal(container.querySelector("[data-fading], .voice-ripples, .voice-orbit"), null);
  });

  it("ramps the same animations across interruptions, settling and calm idle", (t) => {
    const config = { ...NO_GLOW_CONFIG, glassCore: true };
    const view = (state: VoiceOrbState, reducedMotion = false) => (
      <VoiceOrb state={state} effectsConfig={config} reducedMotion={reducedMotion} />
    );
    const { container, rerender, unmount } = render(view("ready", true));
    const track = (selector: string) => {
      const animation = {
        animationName: "stream", playbackRate: 1,
        updatePlaybackRate(rate: number) { this.playbackRate = rate; },
      };
      Object.defineProperty(container.querySelector(selector), "getAnimations", {
        value: () => [{ transitionProperty: "opacity" }, animation],
      });
      return animation;
    };
    const first = track(".voice-silk svg:first-child");
    const second = track(".voice-silk svg + svg");
    const glow = track(".voice-current");
    const rates = () => [first.playbackRate, second.playbackRate, glow.playbackRate];
    let frame: FrameRequestCallback = () => assert.fail("missing ramp");
    t.mock.method(globalThis, "requestAnimationFrame", (cb: FrameRequestCallback) => {
      frame = cb;
      return 123;
    });
    const cancel = t.mock.method(globalThis, "cancelAnimationFrame", () => {});
    t.mock.method(performance, "now", () => 0);
    rerender(view("ready"));
    assert.deepEqual(rates(), [0.4, 0, 0]);
    rerender(view("recording"));
    frame(350);
    assert.deepEqual(rates(), [0.7, 0.5, 0.5]);
    rerender(view("stt"));
    assert.deepEqual(rates(), [0.7, 0.5, 0.5]);
    rerender(view("thinking"));
    assert.deepEqual(rates(), [0.7, 0.5, 0.5]);
    assert.ok(cancel.mock.calls.some(call => call.arguments[0] === 123));
    frame(500);
    assert.deepEqual(rates(), [1, 1, 2.8]);
    rerender(view("tts"));
    frame(350);
    assert.deepEqual(rates(), [1, 1, 1]);
    rerender(view("complete"));
    frame(1500);
    assert.deepEqual(rates(), [0.7, 0.5, 0.5]);
    rerender(view("ready"));
    frame(3000);
    assert.deepEqual(rates(), [0.4, 0, 0]);
    rerender(view("recording"));
    const before = cancel.mock.callCount();
    unmount();
    assert.equal(cancel.mock.callCount(), before + 1);
  });

  it("changes the contour after one traverse and closes the full cycle without a seam", () => {
    const tracks = ribbonKeyframes();
    assert.equal(tracks.length, 2);
    tracks.forEach((frames, index) => {
      const start = `path("${restingRibbon[index]}")`;
      assert.equal(frames[0].d, start);
      assert.equal(frames.at(-1)?.d, start);
      assert.notEqual(frames[(frames.length - 1) / 2].d, start);
      for (const frame of frames) {
        const path = String(frame.d);
        assert.doesNotMatch(path, /NaN|Infinity/);
        assert.equal(path.match(/M/g)?.length, index === 0 ? 1 : 13);
      }
    });
  });

  it("keeps the full ribbon mounted through a turn", () => {
    const view = (state: VoiceOrbState) => <VoiceOrb state={state} calmIdle />;
    const { container, rerender } = render(view("ready"));
    const stream = () => container.querySelector(".voice-silk svg:first-child");
    const first = stream();
    assert.ok(first);
    const paths = Array.from(first.querySelectorAll("path"));
    assert.deepEqual(paths.map(path => path.getAttribute("d")?.match(/M/g)?.length), [1, 13]);
    for (const state of ["recording", "stt", "thinking", "tts", "complete", "ready"] as const) {
      rerender(view(state));
      assert.equal(stream(), first);
      first.querySelectorAll("path").forEach((path, i) => assert.equal(path, paths[i]));
    }
  });

  it("keeps the inner stream during calm idle without waking the other effects", () => {
    const { container, rerender } = render(<VoiceOrb state="ready" calmIdle />);
    assert.ok(container.querySelector(".voice-glass-idle .voice-silk"));
    assert.equal(container.querySelector(".animate-orb-breath, .animate-orb-fluid-idle, .voice-orbit"), null);
    rerender(<VoiceOrb state="ready" calmIdle reducedMotion />);
    assert.ok(container.querySelector(".voice-glass-still"));
    rerender(<VoiceOrb state="ready" calmIdle disabled />);
    assert.ok(container.querySelector(".voice-glass-still"));
    rerender(<VoiceOrb state="thinking" />);
    assert.ok(container.querySelector(".voice-glass-live"));
    rerender(<VoiceOrb state="ready" />);
    assert.ok(container.querySelector(".voice-glass-idle"));
  });

  it("switches direction and responds only to the active audio source", () => {
    const { container, rerender } = render(<VoiceOrb state="recording" inputLevel={0.5} outputLevel={1} />);
    const silk = () => container.querySelector<HTMLElement>(".voice-silk")?.style.transform;
    assert.ok(container.querySelector('[data-flow="recording"] .voice-glass-live'));
    assert.equal(silk(), "scaleY(1.25)");
    rerender(<VoiceOrb state="tts" inputLevel={0.5} outputLevel={1} />);
    assert.ok(container.querySelector('[data-flow="tts"] .voice-glass-live'));
    assert.equal(silk(), "scaleY(1.5)");
    rerender(<VoiceOrb state="tts" outputLevel={1} reducedMotion />);
    assert.ok(container.querySelector('[data-flow="still"] .voice-glass'));
    assert.equal(container.querySelector(".voice-glass-live"), null);
    assert.equal(silk(), "scaleY(1)");
    rerender(<VoiceOrb state="ready" effectsConfig={{ ...NO_GLOW_CONFIG, glassCore: false }} />);
    assert.equal(container.querySelector(".voice-glass"), null);
  });

  it("limits FFT frames, draws a closed ring and stops for reduced motion", (t) => {
    let frame: FrameRequestCallback = () => assert.fail("frame missing");
    t.mock.method(globalThis, "requestAnimationFrame", (cb: FrameRequestCallback) => {
      frame = cb;
      return 42;
    });
    const cancel = t.mock.method(globalThis, "cancelAnimationFrame", () => {});
    let samples = 0;
    const mic = { current: {
      context: { sampleRate: 48000 },
      frequencyBinCount: 1024,
      getByteFrequencyData(data: Uint8Array) { samples++; data.fill(128); },
    } as unknown as AnalyserNode };
    const { container, rerender } = render(<VoiceOrb state="recording" inputLevel={0.4} micAnalyserRef={mic} />);
    frame(100);
    frame(116);
    assert.equal(samples, 1);
    frame(134);
    assert.equal(samples, 2);
    assert.match(container.querySelector("button > svg path")?.getAttribute("d") ?? "", /^M .* Z$/);
    assert.ok(container.querySelector(".voice-orbit"));
    rerender(<VoiceOrb state="recording" reducedMotion inputLevel={0.4} micAnalyserRef={mic} />);
    assert.equal(container.querySelector(".voice-orbit"), null);
    assert.equal(container.querySelector("button > svg"), null);
    assert.ok(cancel.mock.calls.some(call => call.arguments[0] === 42));
  });

  it("retains speech peaks across FFT sizes and ignores high frequency noise", () => {
    for (const size of [256, 1024]) {
      const bins = new Uint8Array(size);
      bins[size / 2] = 255;
      assert.deepEqual(speechBands(bins, 48000), Array(40).fill(0));
      bins[size / 16] = 255;
      assert.equal(Math.max(...speechBands(bins, 48000)), 1);
    }
  });

  it("decays towards the target without dipping below the base radius", () => {
    assert.equal(approachRadius(66, 66), 66);
    assert.ok(approachRadius(67, 66) > 66);
    assert.ok(approachRadius(66, 67) > 66);
  });
});
