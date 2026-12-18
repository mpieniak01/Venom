import "./component-test-setup";
import assert from "node:assert/strict";
import { afterEach, it, mock } from "node:test";
import { act, cleanup, renderHook } from "@testing-library/react";
import { useAvatarSpeech } from "../components/avatar/avatar-speech";

const originalAudio = Object.getOwnPropertyDescriptor(globalThis, "Audio");
const originalFetch = globalThis.fetch;
const recording = {
  mime_type: "audio/wav",
  audio_base64: "AA==",
  cues: [{ time_ms: 0, jaw: 0 }, { time_ms: 100, jaw: 0.63 }, { time_ms: 200, jaw: 0 }],
};

function setup(fetch: typeof globalThis.fetch) {
  const players: HTMLAudioElement[] = [];
  globalThis.fetch = fetch;
  globalThis.Audio = window.Audio;
  const media = window.HTMLMediaElement.prototype;
  mock.method(media, "play", async function (this: HTMLAudioElement) {
    players.push(this);
    this.dispatchEvent(new window.Event("playing"));
  });
  mock.method(media, "pause", () => undefined);
  mock.method(media, "load", () => undefined);
  return { players, ...renderHook(useAvatarSpeech) };
}

afterEach(() => {
  cleanup();
  mock.restoreAll();
  globalThis.fetch = originalFetch;
  if (originalAudio) Object.defineProperty(globalThis, "Audio", originalAudio);
  else Reflect.deleteProperty(globalThis, "Audio");
});

it("keeps the normal test phoneme-driven even after a rhythmic comparison", async () => {
  const requests: string[] = [];
  const { result, players } = setup(async (url, init) => {
    assert.match(String(url), /\/audio\/avatar\/lip-sync$/);
    requests.push(JSON.parse(String(init?.body)).text);
    return Response.json(recording);
  });
  await act(() => result.current.play("comparison"));
  assert.equal(result.current.getSpeechJaw?.(), 0);
  act(() => result.current.setMode("legacy"));
  assert.equal(typeof result.current.getSpeechJaw, "undefined");
  await act(() => result.current.play("test"));
  assert.equal(result.current.speech?.status, "speaking");
  assert.equal(players[0].hasAttribute("src"), false);
  players[1].currentTime = 0.1;
  assert.ok((result.current.getSpeechJaw?.() ?? 0) > 0.5);
  players[1].currentTime = 0.2;
  assert.equal(result.current.getSpeechJaw?.(), 0);
  act(() => { players[1].dispatchEvent(new window.Event("ended")); });
  assert.equal(result.current.speech, undefined);
  await act(() => result.current.play("test"));
  act(() => result.current.stopSpeech());
  assert.equal(result.current.getSpeechJaw?.(), 0);
  assert.equal(requests.length, 2);
  assert.match(requests[0], /^Mama/);
  assert.match(requests[1], /^Witaj/);
});

it("rejects missing cues without artificial motion and allows retry", async () => {
  let valid = false;
  const { result } = setup(async () => Response.json(valid ? recording : { ...recording, cues: [] }));
  await act(() => result.current.play("test"));
  assert.equal(result.current.speech?.status, "error");
  assert.equal(result.current.getSpeechJaw?.(), 0);
  valid = true;
  await act(() => result.current.play("test"));
  assert.equal(result.current.speech?.status, "speaking");
});
