import "./component-test-setup";
import assert from "node:assert/strict";
import { it, type TestContext } from "node:test";
import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ConversationAvatarControlSlot, ConversationAvatarControlSlots } from "../components/avatar/conversation-avatar-controls";
import { watchAvatar } from "../lib/avatar/conversation-profile";
import { VoiceCommandCenter } from "../components/voice/voice-command-center";

class VoiceSocket {
  static readonly OPEN = 1;
  static instances: VoiceSocket[] = [];
  readyState = 0;
  sent: Array<string | Blob> = [];
  onopen?: () => void;
  onclose?: (event: { code: number }) => void;
  onmessage?: (event: { data: string }) => void;

  constructor() {
    VoiceSocket.instances.push(this);
  }

  open() {
    this.readyState = VoiceSocket.OPEN;
    this.onopen?.();
  }

  close(code = 1000) {
    this.readyState = 3;
    this.onclose?.({ code });
  }

  send(data: string | Blob) {
    this.sent.push(data);
  }

  receive(data: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
}

class VoiceRecorder {
  static isTypeSupported() { return true; }
  mimeType = "audio/webm;codecs=opus";
  state = "inactive";
  onstop?: () => void;
  ondataavailable?: (event: { data: Blob }) => void;

  start() { this.state = "recording"; }
  requestData() {}
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: new window.Blob(["voice"], { type: this.mimeType }) });
    this.onstop?.();
  }
}

class VoiceAudioContext {
  sampleRate = 48000;
  state = "running";
  destination = {};
  static stopped = 0;
  createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
  createAnalyser() {
    return { connect() {}, disconnect() {}, getByteFrequencyData() {}, getFloatTimeDomainData() {} };
  }
  createBuffer(_channels: number, count: number) {
    return { getChannelData: () => new Float32Array(count) };
  }
  createBufferSource() {
    return { connect() {}, disconnect() {}, start() {}, stop() { VoiceAudioContext.stopped += 1; } };
  }
  async close() { this.state = "closed"; }
}

function replaceProperty(target: object, key: string, value: unknown) {
  const previous = Object.getOwnPropertyDescriptor(target, key);
  Object.defineProperty(target, key, { configurable: true, writable: true, enumerable: true, value });
  return () => {
    if (previous) Object.defineProperty(target, key, previous);
    else Reflect.deleteProperty(target, key);
  };
}

function installVoiceEnvironment(test: TestContext, ttsModelRequest?: (init?: RequestInit) => Response) {
  const restore = [
    replaceProperty(process.env, "NEXT_PUBLIC_ENABLE_AUDIO_INTERFACE", "true"),
    replaceProperty(globalThis, "WebSocket", VoiceSocket),
    replaceProperty(globalThis, "MediaRecorder", VoiceRecorder),
    replaceProperty(globalThis, "AudioContext", VoiceAudioContext),
    replaceProperty(globalThis, "addEventListener", window.addEventListener.bind(window)),
    replaceProperty(globalThis, "removeEventListener", window.removeEventListener.bind(window)),
    replaceProperty(globalThis, "matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} })),
    replaceProperty(navigator, "mediaDevices", {
      getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }),
    }),
    replaceProperty(globalThis, "fetch", async (url: string, init?: RequestInit) => {
      if (url.endsWith("/audio/tts/models") && ttsModelRequest) return ttsModelRequest(init);
      return Response.json(url.endsWith("/audio/status")
        ? {
            enabled: true,
            connected_clients: 1,
            active_recordings: 0,
            runtime_snapshot: { provider: "ollama", model_name: "lfm3-omni:2b" },
          }
        : { models: [] });
    }),
  ];
  test.after(async () => {
    await act(async () => cleanup());
    restore.reverse().forEach((reset) => reset());
    VoiceSocket.instances = [];
    VoiceAudioContext.stopped = 0;
  });
}

it("stops avatar profile work on minimize and remembers a closed window across mounts", async test => {
  installVoiceEnvironment(test);
  test.after(replaceProperty(document, "hidden", false));
  const requests: AbortSignal[] = [];
  const original = globalThis.fetch;
  test.after(replaceProperty(globalThis, "fetch", async (url: string, init?: RequestInit) => {
    if (url !== "/api/v1/avatar/profile") return original(url, init);
    assert.ok(init?.signal);
    requests.push(init.signal);
    return Response.json(null);
  }));
  test.after(() => window.localStorage.removeItem("venom.conversation-avatar.visible"));
  const mount = () => render(<ConversationAvatarControlSlots>
    <ConversationAvatarControlSlot placement="sidebar" />
    <VoiceCommandCenter />
  </ConversationAvatarControlSlots>);
  const view = mount();
  const panel = await screen.findByTestId("conversation-avatar");
  fireEvent.click(within(panel).getByRole("button", { name: "Zwiń awatara" }));
  assert.ok(requests.at(-1)?.aborted);
  const count = requests.length;
  fireEvent.focus(window);
  assert.equal(requests.length, count);
  fireEvent.click(within(panel).getByRole("button", { name: "Pokaż awatara" }));
  assert.equal(requests.length, count + 1);
  fireEvent.click(within(panel).getByRole("button", { name: "Ukryj awatara" }));
  assert.ok(requests.at(-1)?.aborted);
  view.unmount();
  mount();
  assert.equal(screen.queryByTestId("conversation-avatar"), null);
  assert.equal(requests.length, count + 1);
  fireEvent.click(screen.getByRole("button", { name: "Pokaż awatara" }));
  await screen.findByTestId("conversation-avatar");
  assert.equal(requests.length, count + 2);
});

it("reuses the current profile assets across watcher restarts until the revision changes", async test => {
  test.after(replaceProperty(document, "hidden", false));
  let revision = "a";
  let downloads = 0;
  let changes = 0;
  const saved = { current: undefined as string | null | undefined };
  test.after(replaceProperty(globalThis, "fetch", async (url: string) => {
    if (url.includes("/assets/")) {
      downloads++;
      return new Response("mesh");
    }
    return Response.json({ revision, profile: { appearance: {} }, assets: { model: "head.glb" } });
  }));
  const start = () => watchAvatar(() => { changes++; }, true, () => assert.fail("profile unavailable"), saved);
  const first = start();
  test.after(first);
  await waitFor(() => assert.equal(changes, 1));
  first();
  const resumed = start();
  test.after(resumed);
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(changes, 1);
  assert.equal(downloads, 1);
  revision = "b";
  fireEvent.focus(window);
  await waitFor(() => assert.equal(changes, 2));
  assert.equal(downloads, 2);
});

it("keeps Orb voice available with its avatar disabled", async (test) => {
  installVoiceEnvironment(test);
  test.after(replaceProperty(process.env, "NEXT_PUBLIC_ORB_AVATAR_ENABLED", "false"));
  test.after(replaceProperty(process.env, "NEXT_PUBLIC_CHAT2_AVATAR_ENABLED", "true"));
  await act(async () => render(<VoiceCommandCenter />));
  const socket = VoiceSocket.instances.at(-1);
  assert.ok(socket);
  await act(async () => socket.open());
  const record = screen.getByRole<HTMLButtonElement>("button", { name: /Przytrzymaj i mów/ });
  await waitFor(() => assert.equal(record.disabled, false));
  assert.equal(screen.queryByTestId("conversation-avatar"), null);
});

it("streams every chunk without rendering the closed diagnostics and stays busy through the final flush", async test => {
  installVoiceEnvironment(test);
  const starts = test.mock.method(VoiceRecorder.prototype, "start");
  const busy: boolean[] = [];
  let commits = 0;
  await act(async () => render(
    <Profiler id="voice" onRender={() => { commits += 1; }}>
      <VoiceCommandCenter onTurnBusy={value => busy.push(value)} />
    </Profiler>,
  ));
  const socket = VoiceSocket.instances.at(-1);
  assert.ok(socket);
  await act(async () => socket.open());
  const record = screen.getByRole<HTMLButtonElement>("button", { name: /Przytrzymaj i mów/ });
  await waitFor(() => assert.equal(record.disabled, false));
  await act(async () => fireEvent.pointerDown(record));
  const recorder = starts.mock.calls.at(-1)?.this;
  assert.ok(recorder instanceof VoiceRecorder);
  const before = commits;
  const chunks = ["a", "bb", "ccc"].map(text => new window.Blob([text]));
  for (const data of chunks) {
    await act(async () => recorder.ondataavailable?.({ data }));
  }
  assert.equal(commits, before);
  assert.deepEqual(socket.sent.slice(-3), chunks);
  test.mock.timers.enable({ apis: ["setTimeout"] });
  await act(async () => fireEvent.pointerUp(record));
  assert.ok(socket.sent.at(-2) instanceof window.Blob);
  assert.equal(JSON.parse(socket.sent.at(-1) as string).command, "stop_recording");
  act(() => test.mock.timers.tick(1500));
  test.mock.timers.reset();
  assert.deepEqual(busy, [false, true]);
  await act(async () => socket.receive({ type: "processing", status: "stt" }));
  assert.deepEqual(busy, [false, true]);
  await act(async () => socket.receive({ type: "complete" }));
  assert.deepEqual(busy, [false, true, false]);
  fireEvent.click(screen.getByLabelText(/diagnostyka dev/i));
  assert.ok(await screen.findByText("Chunki: 4"));
  assert.ok(screen.getByText("media:5B"));
});

it("plays identical signed PCM16 samples with native and fallback Base64 decoding", async (test) => {
  installVoiceEnvironment(test);
  const channels: Float32Array[] = [];
  test.mock.method(VoiceAudioContext.prototype, "createBuffer", (_channels: number, count: number) => {
    const channel = new Float32Array(count);
    channels.push(channel);
    return { getChannelData: () => channel };
  });
  await act(async () => render(<VoiceCommandCenter />));
  const [socket] = VoiceSocket.instances;
  await act(async () => socket.open());
  const receive = (audio: string) => act(async () => {
    socket.receive({ type: "audio_response", audio, sample_rate: 24000 });
  });
  const encoded = "AID//wAA/38=";
  const expected = new Float32Array([-1, -1 / 32768, 0, 32767 / 32768]);
  const native = test.mock.fn((input: string) => {
    const bytes = Buffer.from(input, "base64");
    return new Uint8Array(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  });
  const restore = replaceProperty(Uint8Array, "fromBase64", native);
  test.after(restore);
  await receive(encoded);
  assert.equal(native.mock.callCount(), 1);
  assert.deepEqual(channels, [expected]);

  replaceProperty(Uint8Array, "fromBase64", undefined);
  await receive(encoded);
  assert.deepEqual(channels, [expected, expected]);
  await receive("AA==");
  assert.equal(channels.length, 2, "an incomplete PCM16 sample must not start playback");
});

it("returns the avatar to idle when changing the TTS voice interrupts playback", async (test) => {
  test.after(replaceProperty(globalThis, "Element", window.Element));
  test.after(replaceProperty(window.Element.prototype, "scrollIntoView", () => {}));
  const models = [
    { id: "first", label: "Pierwszy głos", path: "first.onnx" },
    { id: "second", label: "Drugi głos", path: "second.onnx" },
  ];
  let currentModel = "first.onnx";
  installVoiceEnvironment(test, (init) => {
    if (init?.method === "POST") {
      currentModel = JSON.parse(String(init.body)).model;
      return Response.json({ effective_tts_model_path: currentModel });
    }
    return Response.json({ models, current_model_path: currentModel });
  });
  await act(async () => render(<VoiceCommandCenter />));
  const socket = VoiceSocket.instances.at(-1);
  assert.ok(socket);
  await act(async () => socket.open());
  const avatar = await screen.findByTestId("conversation-avatar");
  await act(async () => socket.receive({ type: "audio_response", audio: "AAABAAIAAwA=", sample_rate: 24000 }));
  assert.equal(avatar.dataset.avatarState, "SPEAKING");
  const voice = await screen.findByRole("combobox", { name: "Głos TTS" });
  await act(async () => fireEvent.keyDown(voice, { key: "ArrowDown" }));
  const secondVoice = await screen.findByRole("option", { name: "Drugi głos" });
  await act(async () => fireEvent.keyDown(secondVoice, { key: "Enter" }));
  assert.equal(currentModel, "second.onnx");
  assert.equal(VoiceAudioContext.stopped, 1);
  assert.equal(avatar.dataset.avatarState, "OFFLINE");
  await waitFor(() => assert.notEqual(VoiceSocket.instances.at(-1), socket), { timeout: 2500 });
  const reconnected = VoiceSocket.instances.at(-1);
  assert.ok(reconnected);
  await act(async () => reconnected.open());
  assert.equal(avatar.dataset.avatarState, "IDLE");
});

it("keeps the attached image, audio, sources, and follow-up on the Full voice connection", async (test) => {
  installVoiceEnvironment(test);
  await act(async () => render(
    <ConversationAvatarControlSlots>
      <ConversationAvatarControlSlot placement="sidebar" />
      <ConversationAvatarControlSlot placement="mobile" />
      <VoiceCommandCenter />
    </ConversationAvatarControlSlots>,
  ));
  const socket = VoiceSocket.instances.at(-1);
  assert.ok(socket);
  const socketCount = VoiceSocket.instances.length;
  await act(async () => socket.open());

  const imageInput = screen.getByLabelText("Dołącz obraz do pytania głosowego");
  const gif = new window.File(["image"], "invalid.gif", { type: "image/gif" });
  fireEvent.change(imageInput, { target: { files: [gif] } });
  assert.match(screen.getByRole("alert").textContent ?? "", /JPEG lub PNG/);

  const image = new window.File(["screen"], "screen.png", { type: "image/png" });
  fireEvent.change(imageInput, { target: { files: [image] } });
  const record = screen.getByRole<HTMLButtonElement>("button", { name: /Przytrzymaj i mów/ });
  await waitFor(() => assert.equal(record.disabled, false));

  const recordTurn = async () => {
    const start = socket.sent.length;
    await act(async () => fireEvent.pointerDown(record));
    await act(async () => fireEvent.pointerUp(record));
    const frames = socket.sent.slice(start);
    assert.equal(frames.length, 4);
    const [configuration, startRecording, audio, stopRecording] = frames;
    assert.equal(JSON.parse(configuration as string).command, "audio_config");
    assert.ok(audio instanceof window.Blob);
    assert.deepEqual(JSON.parse(stopRecording as string), { command: "stop_recording" });
    return JSON.parse(startRecording as string);
  };

  const first = await recordTurn();
  const listeningAvatar = await screen.findByTestId("conversation-avatar");
  assert.equal(listeningAvatar.dataset.avatarState, "LISTENING");
  await waitFor(() => assert.equal(listeningAvatar.dataset.avatarState, "IDLE"), { timeout: 2500 });
  assert.equal(first.command, "start_recording");
  assert.equal(first.multimodal, true);
  assert.equal(first.image, "c2NyZWVu");
  assert.equal(record.disabled, true);
  await act(async () => socket.receive({ type: "complete" }));
  assert.equal(record.disabled, true);
  await act(async () => socket.receive({ type: "complete", multimodal: true, no_speech: true }));
  assert.equal(record.disabled, false);
  assert.ok(screen.getByText("screen.png"));
  await screen.findByText("Nie rozpoznano mowy.");
  const retry = await recordTurn();
  assert.equal(retry.image, "c2NyZWVu");
  const windowPanel = await screen.findByTestId("conversation-avatar");
  assert.equal(windowPanel.parentElement, document.body);
  assert.equal(windowPanel.dataset.layout, "float");
  const sidebar = within(screen.getByTestId("conversation-avatar-control-sidebar"));
  const mobileBar = within(screen.getByTestId("conversation-avatar-control-mobile"));
  assert.equal(sidebar.getByRole("button", { name: "Ukryj awatara" }).getAttribute("aria-expanded"), "true");
  fireEvent.click(within(windowPanel).getByRole("button", { name: "Ukryj awatara" }));
  assert.equal(screen.queryByTestId("conversation-avatar"), null);
  fireEvent.click(sidebar.getByRole("button", { name: "Pokaż awatara" }));
  await screen.findByTestId("conversation-avatar");
  fireEvent.click(mobileBar.getByRole("button", { name: "Ukryj awatara" }));
  assert.equal(screen.queryByTestId("conversation-avatar"), null);
  fireEvent.click(mobileBar.getByRole("button", { name: "Pokaż awatara" }));
  await screen.findByTestId("conversation-avatar");
  const avatarState = () => screen.getByTestId("conversation-avatar").getAttribute("data-avatar-state");
  await act(async () => socket.receive({ type: "processing", status: "tts" }));
  assert.equal(avatarState(), "THINKING");
  await act(async () => {
    socket.receive({ type: "response_text", text: "Sprawdź kod błędu.", question: "Co zrobić z błędem?", sources: ["Instrukcja E42"], multimodal: true });
    socket.receive({ type: "audio_response", audio: "AAABAAIAAwA=", sample_rate: 24000 });
    socket.receive({ type: "complete", multimodal: true });
  });
  assert.ok(screen.getByText("Instrukcja E42"));
  await screen.findByText("Sprawdź kod błędu.");
  assert.ok(screen.getByText("Co zrobić z błędem?"));
  assert.equal(screen.queryByText("screen.png"), null);
  assert.equal(avatarState(), "SPEAKING");
  fireEvent.click(screen.getByRole("button", { name: "Zatrzymaj odtwarzanie" }));
  assert.equal(avatarState(), "IDLE");
  assert.equal(VoiceAudioContext.stopped, 1);
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "Odtwórz" })));
  assert.equal(avatarState(), "SPEAKING");
  fireEvent.click(screen.getByRole("button", { name: "Zatrzymaj odtwarzanie" }));
  assert.equal(VoiceAudioContext.stopped, 2);
  assert.equal(VoiceSocket.instances.length, socketCount);

  const next = await recordTurn();
  assert.equal(next.multimodal, true);
  assert.equal(next.image, undefined);
  await act(async () => {
    socket.receive({ type: "response_text", text: "Zacznij od ustawień.", multimodal: true });
    socket.receive({ type: "complete", multimodal: true });
  });
  assert.equal(screen.queryByText("Instrukcja E42"), null);

  fireEvent.click(screen.getByRole("button", { name: "Zakończ rozmowę o obrazie" }));
  const regular = await recordTurn();
  assert.equal(regular.multimodal, false);
  assert.equal(regular.image, undefined);
  assert.equal(VoiceSocket.instances.length, socketCount);

});

it("uses one Full voice socket and unlocks a pending image turn after reconnecting", async (test) => {
  installVoiceEnvironment(test);
  await act(async () => render(<VoiceCommandCenter />));
  assert.equal(VoiceSocket.instances.length, 1);
  const [socket] = VoiceSocket.instances;
  await act(async () => socket.open());

  const imageInput = screen.getByLabelText("Dołącz obraz do pytania głosowego");
  const image = new window.File(["screen"], "screen.png", { type: "image/png" });
  fireEvent.change(imageInput, { target: { files: [image] } });
  const record = screen.getByRole<HTMLButtonElement>("button", { name: /Przytrzymaj i mów/ });
  await waitFor(() => assert.equal(record.disabled, false));

  await act(async () => fireEvent.pointerDown(record));
  await act(async () => fireEvent.pointerUp(record));
  assert.equal(record.disabled, true);

  await act(async () => socket.close(1006));
  assert.equal(screen.queryByText("screen.png"), null);
  await waitFor(() => assert.equal(VoiceSocket.instances.length, 2), { timeout: 2500 });
  await act(async () => VoiceSocket.instances[1].open());
  await waitFor(() => assert.equal(record.disabled, false));
});


it("sends Direct mode before a Full voice turn and preserves explicit agent selection", async (test) => {
  installVoiceEnvironment(test);
  let view!: ReturnType<typeof render>;
  await act(async () => { view = render(<VoiceCommandCenter voiceModePreset="direct" />); });
  const socket = VoiceSocket.instances.at(-1);
  assert.ok(socket);
  await act(async () => socket.open());
  const modes = () => socket.sent.filter((item): item is string => typeof item === "string")
    .map(item => JSON.parse(item)).filter(item => item.command === "voice_mode").map(item => item.mode);
  await waitFor(() => assert.deepEqual(modes(), ["direct"]));
  await act(async () => view.rerender(<VoiceCommandCenter voiceModePreset="standard" />));
  await waitFor(() => assert.deepEqual(modes(), ["direct", "standard"]));
});

it("keeps mode switching busy during microphone permission and rejects a stale mode", async test => {
  installVoiceEnvironment(test);
  let grant!: (stream: Pick<MediaStream, "getTracks">) => void;
  const permission = new Promise<Pick<MediaStream, "getTracks">>(resolve => { grant = resolve; });
  const getUserMedia = test.mock.fn(() => permission);
  const restore = replaceProperty(navigator, "mediaDevices", { getUserMedia });
  const onTurnBusy = test.mock.fn();
  let view!: ReturnType<typeof render>;
  try {
    await act(async () => {
      view = render(<VoiceCommandCenter voiceModePreset="direct" generationMode="interleaved" onTurnBusy={onTurnBusy} />);
    });
    const [socket] = VoiceSocket.instances;
    assert.ok(socket);
    await act(async () => socket.open());
    const record = screen.getByRole<HTMLButtonElement>("button", { name: /Przytrzymaj i mów/ });
    await waitFor(() => assert.equal(record.disabled, false));
    const callsBeforeRecording = getUserMedia.mock.callCount();
    await act(async () => fireEvent.pointerDown(record));
    assert.equal(getUserMedia.mock.callCount(), callsBeforeRecording + 1);
    assert.equal(onTurnBusy.mock.calls.at(-1)?.arguments[0], true);
    await act(async () => {
      view.rerender(<VoiceCommandCenter voiceModePreset="direct" generationMode="audio" onTurnBusy={onTurnBusy} />);
    });
    await act(async () => grant({ getTracks: () => [] }));
    const sent = socket.sent.filter((frame): frame is string => typeof frame === "string")
      .map(frame => JSON.parse(frame).command);
    assert.ok(sent.includes("reset_native_dialogue"));
    assert.ok(!sent.includes("start_recording"));
    assert.equal(onTurnBusy.mock.calls.at(-1)?.arguments[0], false);
  } finally {
    restore();
  }
});

it("Full sends native generation modes, plays audio-only replies and resets the conversation on the same socket", async test => {
  installVoiceEnvironment(test);
  const onTranscriptReady = test.mock.fn();
  let view!: ReturnType<typeof render>;
  await act(async () => {
    view = render(<VoiceCommandCenter voiceModePreset="direct" generationMode="interleaved" onTranscriptReady={onTranscriptReady} />);
  });
  const [socket] = VoiceSocket.instances;
  assert.ok(socket);
  await act(async () => socket.open());

  const record = screen.getByRole<HTMLButtonElement>("button", { name: /Przytrzymaj i mów/ });
  const controls = () => socket.sent
    .filter((frame): frame is string => typeof frame === "string")
    .map(frame => JSON.parse(frame));
  const recordTurn = async () => {
    await waitFor(() => assert.equal(record.disabled, false));
    await act(async () => fireEvent.pointerDown(record));
    await act(async () => fireEvent.pointerUp(record));
    const [start] = controls().filter(frame => frame.command === "start_recording").slice(-1);
    assert.equal(start.multimodal, true);
    assert.equal(start.image, undefined);
    assert.equal(record.disabled, true);
    return start;
  };

  assert.equal((await recordTurn()).generation_mode, "interleaved");
  await act(async () => {
    socket.receive({ type: "response_text", text: "Własny tekst Omni.", multimodal: true, generation_mode: "interleaved" });
    socket.receive({ type: "audio_response", audio: "AAABAAIAAwA=", sample_rate: 24000 });
    socket.receive({ type: "complete", multimodal: true, generation_mode: "interleaved" });
  });
  await screen.findByText("Własny tekst Omni.");
  assert.equal(screen.queryByText("Pytanie głosowe"), null);
  await screen.findByRole("button", { name: "Zatrzymaj odtwarzanie" });
  fireEvent.click(screen.getByRole("button", { name: "Zatrzymaj odtwarzanie" }));

  await act(async () => {
    view.rerender(<VoiceCommandCenter voiceModePreset="direct" generationMode="audio" onTranscriptReady={onTranscriptReady} />);
  });
  assert.equal(controls().at(-1).command, "reset_native_dialogue");
  await act(async () => {
    view.rerender(<VoiceCommandCenter voiceModePreset="direct" generationMode="interleaved" onTranscriptReady={onTranscriptReady} />);
  });
  assert.equal(screen.queryByRole("button", { name: "Zakończ natywną rozmowę" }), null);
  await act(async () => {
    view.rerender(<VoiceCommandCenter voiceModePreset="direct" generationMode="audio" onTranscriptReady={onTranscriptReady} />);
  });
  assert.equal((await recordTurn()).generation_mode, "audio");
  await act(async () => {
    socket.receive({ type: "response_text", text: null, multimodal: true, generation_mode: "audio" });
    socket.receive({ type: "audio_response", audio: "AAABAAIAAwA=", sample_rate: 24000 });
    socket.receive({ type: "complete", multimodal: true, generation_mode: "audio" });
  });
  await screen.findByText("Odpowiedź dźwiękowa");
  assert.equal(screen.queryByText("Własny tekst Omni."), null);
  assert.equal(screen.queryByText("Pytanie głosowe"), null);
  assert.equal(onTranscriptReady.mock.callCount(), 0);
  await screen.findByRole("button", { name: "Zatrzymaj odtwarzanie" });
  fireEvent.click(screen.getByRole("button", { name: "Zatrzymaj odtwarzanie" }));
  fireEvent.click(screen.getByRole("button", { name: "Zakończ natywną rozmowę" }));
  assert.equal(controls().at(-1).command, "end_native_dialogue");
  assert.equal(screen.queryByText("Odpowiedź dźwiękowa"), null);
  assert.equal(VoiceSocket.instances.length, 1);

  assert.equal((await recordTurn()).generation_mode, "audio");
  await act(async () => {
    socket.receive({
      type: "error", multimodal: true, generation_mode: "audio", reason_code: "omni_native_unavailable",
    });
  });
  await screen.findByText(/Wybrany tryb natywny Omni jest niedostępny/);
  assert.equal(record.disabled, false);

  assert.equal((await recordTurn()).generation_mode, "audio");
  const avatar = await screen.findByTestId("conversation-avatar");
  assert.equal(avatar.dataset.avatarState, "ERROR");
  await act(async () => {
    socket.receive({ type: "processing", status: "transcribing" });
    socket.receive({ type: "complete", multimodal: true, no_speech: true });
  });
  assert.notEqual(avatar.dataset.avatarState, "ERROR");
  assert.equal(VoiceSocket.instances.length, 1);

  assert.equal((await recordTurn()).generation_mode, "audio");
  await act(async () => socket.receive({ type: "audio_response", audio: "AAABAAIAAwA=", sample_rate: 24000 }));
  await screen.findByRole("button", { name: "Zatrzymaj odtwarzanie" });
  const stoppedBeforeCancel = VoiceAudioContext.stopped;
  fireEvent.click(screen.getByRole("button", { name: "Anuluj odpowiedź Omni" }));
  assert.equal(VoiceAudioContext.stopped, stoppedBeforeCancel + 1);
  const cancel = controls().at(-1);
  assert.equal(cancel.command, "reset_native_dialogue");
  assert.equal(typeof cancel.cancel_id, "string");
  await act(async () => {
    socket.receive({ type: "response_text", text: "Stara odpowiedź", multimodal: true, generation_mode: "audio" });
    socket.receive({ type: "audio_response", audio: "AAABAAIAAwA=", sample_rate: 24000 });
    socket.receive({ type: "complete", multimodal: true, generation_mode: "audio" });
    socket.receive({ type: "native_dialogue_reset", cancel_id: "unrelated" });
  });
  assert.equal(screen.queryByText("Stara odpowiedź"), null);
  assert.equal(screen.queryByRole("button", { name: "Zatrzymaj odtwarzanie" }), null);
  assert.equal(record.disabled, true);
  await act(async () => socket.receive({ type: "native_dialogue_reset", cancel_id: cancel.cancel_id, cancelled: true }));
  await screen.findByText("Odpowiedź Omni anulowana.");
  assert.equal(record.disabled, false);

  assert.equal((await recordTurn()).generation_mode, "audio");
  await act(async () => socket.receive({ type: "audio_response", audio: "AAABAAIAAwA=", sample_rate: 24000 }));
  const replay = screen.getByRole<HTMLButtonElement>("button", { name: "Odtwórz" });
  assert.equal(replay.disabled, false);
  fireEvent.click(screen.getByRole("button", { name: "Anuluj odpowiedź Omni" }));
  assert.equal(replay.disabled, true);
  const lateCancel = controls().at(-1);
  await act(async () => {
    socket.receive({ type: "response_text", text: null, multimodal: true, generation_mode: "audio" });
    socket.receive({ type: "complete", multimodal: true, generation_mode: "audio" });
    socket.receive({ type: "native_dialogue_reset", cancel_id: lateCancel.cancel_id, cancelled: false });
  });
  await screen.findByText("Omni ukończył odpowiedź przed anulowaniem.");
  await screen.findByText("Odpowiedź dźwiękowa");
  assert.equal(record.disabled, false);
  assert.equal(replay.disabled, false);
  await act(async () => fireEvent.click(replay));
  await screen.findByRole("button", { name: "Zatrzymaj odtwarzanie" });
});

it("plays a local greeting on missing input, replays it and preserves real errors", async (test) => {
  installVoiceEnvironment(test);
  const originalFetch = globalThis.fetch;
  let requests = 0;
  let plays = 0;
  test.after(replaceProperty(globalThis, "fetch", async (url: string, init?: RequestInit) => {
    if (!url.endsWith("/chat/audio/speak")) return originalFetch(url, init);
    const body = JSON.parse(String(init?.body));
    assert.equal(body.prefer_native, false);
    assert.match(body.text, /Tu Venom/);
    requests++;
    return new Response(new Uint8Array([1, 2]));
  }));
  test.after(replaceProperty(VoiceAudioContext.prototype, "decodeAudioData", async () => ({})));
  test.after(replaceProperty(VoiceAudioContext.prototype, "createBufferSource", () => ({
    connect() {}, disconnect() {}, start() { plays++; }, stop() {},
  })));
  test.after(replaceProperty(navigator.mediaDevices, "getUserMedia", async () => {
    throw new DOMException("missing", "NotFoundError");
  }));
  await act(async () => render(<VoiceCommandCenter />));
  const socket = VoiceSocket.instances.at(-1);
  assert.ok(socket);
  await act(async () => socket.open());
  const record = screen.getByRole("button", { name: /Przytrzymaj i mów/ });
  await act(async () => { fireEvent.pointerDown(record); });
  await waitFor(() => assert.equal(plays, 1));
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Odtwórz" })); });
  await waitFor(() => assert.equal(plays, 2));
  assert.equal(requests, 1);
  await act(async () => socket.receive({ type: "complete", status: "no_transcript" }));
  await waitFor(() => assert.equal(plays, 3));
  await act(async () => socket.receive({ type: "error", message: "runtime unavailable" }));
  await screen.findByText("runtime unavailable");
  assert.equal(screen.getByTestId("conversation-avatar").dataset.avatarState, "ERROR");
  assert.equal(requests, 2);
  assert.equal(plays, 3);
});

it("allows recording again after a stalled greeting request expires", async (test) => {
  installVoiceEnvironment(test);
  const originalFetch = globalThis.fetch;
  const schedule = window.setTimeout.bind(window);
  let expire: (() => void) | undefined;
  test.after(replaceProperty(window, "setTimeout", (callback: () => void, delay?: number) => {
    if (delay === 20_000) expire = callback;
    return schedule(callback, delay);
  }));
  test.after(replaceProperty(globalThis, "fetch", (url: string, init?: RequestInit) => {
    if (!url.endsWith("/chat/audio/speak")) return originalFetch(url, init);
    return new Promise<Response>((_, reject) => {
      init?.signal?.addEventListener("abort", () => reject(init.signal?.reason), { once: true });
    });
  }));

  await act(async () => render(<VoiceCommandCenter />));
  const socket = VoiceSocket.instances.at(-1);
  assert.ok(socket);
  await act(async () => socket.open());
  const record = screen.getByRole<HTMLButtonElement>("button", { name: /Przytrzymaj i mów/ });
  await act(async () => socket.receive({ type: "complete", status: "no_transcript" }));
  assert.equal(record.disabled, true);
  assert.ok(expire);
  await act(async () => expire?.());
  assert.equal(record.disabled, false);
});
