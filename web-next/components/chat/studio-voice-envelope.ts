const ENVELOPE_RATE = 50;

/** Sample speech energy separately from playback, which keeps its original output and clock. */
export async function decodeStudioVoiceEnvelope(blob: Blob, signal?: AbortSignal): Promise<((time: number) => number) | undefined> {
  if (typeof AudioContext === "undefined") return undefined;
  const context = new AudioContext();
  try {
    const data = await blob.arrayBuffer();
    if (signal?.aborted) return undefined;
    const audio = await context.decodeAudioData(data);
    if (signal?.aborted) return undefined;
    const sampleRate = audio.sampleRate;
    const frames = Math.max(1, Math.round(sampleRate / ENVELOPE_RATE));
    const channels = Array.from({ length: audio.numberOfChannels }, (_, index) => audio.getChannelData(index));
    const levels = new Float32Array(Math.ceil(audio.length / frames));
    let peak = 0;
    for (let index = 0; index < levels.length; index++) {
      const start = index * frames;
      const end = Math.min(start + frames, audio.length);
      let sum = 0;
      for (const channel of channels) {
        for (let frame = start; frame < end; frame++) sum += channel[frame] ** 2;
      }
      const level = Math.sqrt(sum / ((end - start) * channels.length));
      levels[index] = level;
      peak = Math.max(peak, level);
    }

    const scale = Math.max(0.06, peak * 0.62);
    let jaw = 0;
    for (let index = 0; index < levels.length; index++) {
      const target = 0.73 * Math.min(1, Math.max(0, levels[index] - 0.009) / scale) ** 0.72;
      jaw += (target - jaw) * (target > jaw ? 0.68 : 0.43);
      levels[index] = jaw;
    }
    return time => {
      const position = time * sampleRate / frames;
      const index = Math.floor(position);
      const previous = levels[index] ?? 0;
      return previous + ((levels[index + 1] ?? 0) - previous) * (position - index);
    };
  } finally {
    void context.close().catch(() => undefined);
  }
}
