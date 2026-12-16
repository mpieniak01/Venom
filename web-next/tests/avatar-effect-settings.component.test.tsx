import "./component-test-setup";
import { useState } from "react";
import assert from "node:assert/strict";
import { afterEach, it, type TestContext } from "node:test";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AvatarEffectSettingsControls, AvatarStudio } from "../components/avatar/avatar-studio";
import { builtInAvatarEffects, hologramAvatarEffect, horizontalAvatarEffect, type AvatarEffect, type AvatarEffectSettings, type AvatarEffectOrigin } from "../lib/avatar/effect-presets";
import { AvatarEffectLibrary, useAvatarEffects } from "../components/avatar/avatar-effects";
import { useAvatarOperation } from "../components/avatar/use-avatar-operation";
import { builtInAvatarModels, type AvatarAppearance } from "../lib/avatar/model-library";
import { avatarLayers } from "../components/avatar/avatar-state";

afterEach(cleanup);

function controls(appearance: AvatarAppearance, comparing = false) {
  const events: unknown[] = [];
  const record = (value: unknown) => events.push(value);
  const settings: AvatarEffectSettings = { ...horizontalAvatarEffect, tint: "#df420a" };
  function Panel() {
    const [current, setCurrent] = useState(appearance);
    return <AvatarEffectSettingsControls appearance={current} overlayEffectId={horizontalAvatarEffect.id}
      {...avatarLayers(current, true, comparing)}
      effects={builtInAvatarEffects} settings={settings} overlayDisabled={comparing} settingsDisabled={comparing}
      onAppearanceChange={(next) => {
        record(next);
        setCurrent(next);
      }} onOverlayChange={record} onOverlayStrengthChange={record} onSettingsChange={record} />;
  }
  render(<Panel />);
  fireEvent.click(screen.getByText("Ustawienia efektu"));
  return events;
}

it("lets the user opt into overlay without rewriting a legacy full profile on mount", () => {
  const events = controls({ mode: "neural", color: "#635141" });
  const mode = screen.getByLabelText("Tryb efektu") as HTMLSelectElement;
  assert.equal(mode.selectedOptions[0].textContent, "Pełna stylizacja (poprzednia wersja)");
  assert.equal(screen.queryByLabelText("Siła efektu"), null);
  assert.deepEqual(events, []);
  fireEvent.change(mode, { target: { value: "overlay" } });
  assert.deepEqual(events, [{ mode: "neural", color: "#635141", overlay: true, effectMode: "overlay" }]);
  assert.ok(screen.getByLabelText("Siła efektu"));
});

it("edits all eight effects, tint and strength independently from the base material", () => {
  const events = controls({ mode: "natural", color: "#635141", effectMode: "overlay", overlay: true });
  const effect = screen.getByLabelText("Efekt") as HTMLSelectElement;
  assert.equal(effect.options.length, 9);
  fireEvent.change(effect, { target: { value: "surface-hologram" } });
  fireEvent.change(screen.getByLabelText("Siła efektu"), { target: { value: "0" } });
  fireEvent.change(screen.getByLabelText("Kolor efektu"), { target: { value: "#aa33aa" } });
  fireEvent.click(screen.getByText("Automatyczny"));
  fireEvent.change(screen.getByLabelText("Tryb efektu"), { target: { value: "full" } });
  fireEvent.change(effect, { target: { value: "" } });
  const full = { mode: "natural", color: "#635141", effectMode: "full", overlay: true };
  assert.deepEqual(events, ["surface-hologram", 0, { tint: "#aa33aa" }, { tint: undefined },
    full, { ...full, overlay: false }, ""]);
});

it("locks the shared base and intensity during comparison, including real zero", () => {
  controls({ mode: "neural", color: "#635141", effectMode: "overlay", overlayStrength: 0 }, true);
  assert.equal((screen.getByLabelText("Siła efektu") as HTMLInputElement).value, "0");
  assert.ok(screen.getByLabelText("Tryb efektu").matches(":disabled"));
  assert.ok(screen.getByLabelText("Kolor efektu").matches(":disabled"));
});


it("keeps the mode and effect choices accessible after disabling a legacy neural effect", () => {
  const events = controls({ mode: "neural", color: "#abc123" });
  const effect = screen.getByLabelText("Efekt") as HTMLSelectElement;
  fireEvent.change(effect, { target: { value: "" } });
  const mode = screen.getByLabelText("Tryb efektu") as HTMLSelectElement;
  assert.equal(mode.value, "full");
  assert.equal(effect.value, "");
  fireEvent.change(mode, { target: { value: "overlay" } });
  assert.equal(mode.value, "overlay");
  assert.equal(effect.value, "");
  fireEvent.change(effect, { target: { value: "surface-nova" } });
  assert.deepEqual(events, [
    { mode: "neural", color: "#abc123", effectMode: "full", overlay: false }, "",
    { mode: "neural", color: "#abc123", effectMode: "overlay", overlay: false }, "surface-nova",
  ]);
});

// Exercise the real storage calls with a successful transaction followed by failed reads.
function interruptedEffectRefresh(context: TestContext) {
  const effects = new Map(builtInAvatarEffects.map(effect => [effect.id, effect]));
  const assignments = new Map<string, { modelId: string; effectId: string }>();
  const origins: AvatarEffectOrigin[] = [];
  let failedReads = 0;
  let writes = 0;
  const request = <T,>(result?: T, fail = false) => {
    const value: { result?: T; onsuccess?: () => void; onerror?: () => void } = { result };
    queueMicrotask(() => fail ? value.onerror?.() : value.onsuccess?.());
    return value;
  };
  const previous = Object.getOwnPropertyDescriptor(globalThis, "indexedDB");
  Object.defineProperty(globalThis, "indexedDB", { configurable: true, value: {
    open: () => request({
      close() {},
      transaction(_stores: string[], mode: IDBTransactionMode) {
        const transaction = {
          oncomplete: undefined as (() => void) | undefined,
          objectStore(store: string) {
            switch (store) {
              case "effects": return {
                getAll: () => request([...effects.values()], failedReads-- > 0),
                getKey: (id: string) => request(effects.has(id) ? id : undefined),
                add: (effect: AvatarEffect) => request(effects.set(effect.id, effect)),
              };
              case "effect-assignments": return {
                getAll: () => request([...assignments.values()]),
                put: (entry: { modelId: string; effectId: string }) => request(assignments.set(entry.modelId, entry)),
              };
              case "effect-origins": return {
                getAll: () => request(origins),
                put: (entry: AvatarEffectOrigin) => request(origins.push(entry)),
                delete: () => request(),
              };
              case "models": return {
                getAll: () => request([...builtInAvatarModels]),
                getKey: (id: string) => request(id),
              };
              default: return { getAll: () => request([]), get: () => request() };
            }
          },
        };
        if (mode === "readwrite") {
          writes += 1;
          failedReads = 2;
        }
        setImmediate(() => transaction.oncomplete?.());
        return transaction;
      },
    }),
  } });
  context.after(() => {
    if (previous) Object.defineProperty(globalThis, "indexedDB", previous);
    else Reflect.deleteProperty(globalThis, "indexedDB");
  });
  return () => writes;
}

for (const action of ["save", "assign", "source"] as const) {
  it(`completes a committed effect ${action} once when refresh is retried`, async (context) => {
    const countWrites = interruptedEffectRefresh(context);
    const selected = hologramAvatarEffect.id;
    let applied = 0;
    function Panel() {
      const library = useAvatarEffects("tripo", useAvatarOperation(), false);
      const onApply = () => { applied += 1; };
      return <>
        <AvatarEffectLibrary library={library} modelName="Tripo 2" settings={horizontalAvatarEffect}
          previewEffectId={selected} comparing={false} onPreview={() => undefined} prepareAssignment={() => onApply} />
        <button type="button" disabled={!library.canEdit} onClick={() => {
          void library.assign(selected, onApply, { point: [0.1, 0.2, 0.3] });
        }}>Test source save</button>
        <span data-testid="assigned-effect">{library.effect?.name}</span>
        <span data-testid="assigned-origin">{JSON.stringify(library.effect?.origin?.point)}</span>
      </>;
    }
    render(<Panel />);
    const name = screen.getByLabelText("Nazwa efektu") as HTMLInputElement;
    await waitFor(() => assert.equal(name.disabled, false));
    if (action === "save") fireEvent.change(name, { target: { value: "Własny efekt" } });
    const label = action === "save" ? "Zapisz jako nowy efekt"
      : action === "assign" ? /^Zapisz efekt .* dla modelu$/ : "Test source save";
    fireEvent.click(screen.getByRole("button", { name: label }));

    const retry = await screen.findByRole("button", { name: "Odśwież ponownie" });
    assert.equal(applied, 0);
    assert.equal(countWrites(), 1);
    assert.equal(name.disabled, true);
    if (action === "save") assert.equal(name.value, "Własny efekt");
    fireEvent.click(retry);
    await waitFor(() => assert.equal(retry.matches(":disabled"), false));
    assert.equal(applied, 0);
    fireEvent.click(retry);
    await waitFor(() => assert.equal(applied, 1));
    assert.equal(countWrites(), 1);
    assert.equal(name.value, "");
    assert.equal(screen.getByTestId("assigned-effect").textContent,
      action === "save" ? "Własny efekt" : hologramAvatarEffect.name);
    if (action === "source") assert.equal(screen.getByTestId("assigned-origin").textContent, "[0.1,0.2,0.3]");
    assert.equal(!!screen.queryByRole("button", { name: "Odśwież ponownie" }), false);
  });
}

function sharedProfile() {
  const model = builtInAvatarModels[0];
  return { revision: "published", assets: {}, profile: {
    modelId: model.id, modelName: model.name, appearance: model.appearance,
    effect: { ...horizontalAvatarEffect, tint: "#df420a", origin: { point: [0.1, 0.2, 0.3] } },
    effectsVisible: true,
  } };
}

async function retryLibraryRefresh() {
  const retry = await screen.findByRole("button", { name: "Odśwież ponownie" });
  fireEvent.click(retry);
  await waitFor(() => assert.equal(retry.matches(":disabled"), false));
  fireEvent.click(retry);
  await waitFor(() => assert.equal(!!screen.queryByRole("button", { name: "Odśwież ponownie" }), false));
}

it("keeps local Studio edits when the shared profile becomes available", async (context) => {
  interruptedEffectRefresh(context);
  let available = false;
  const fetchProfile = context.mock.method(globalThis, "fetch", async () =>
    available ? Response.json(sharedProfile()) : new Response(null, { status: 503 }));
  render(<AvatarStudio />);

  fireEvent.click(await screen.findByRole("button", { name: "Otwórz lokalne Studio" }));
  const effects = screen.getByRole("switch", { name: "Efekty wizualne" });
  fireEvent.click(effects);
  available = true;
  fireEvent(window, new Event("focus"));
  await waitFor(() => assert.equal(!!screen.queryByText("Nie udało się zsynchronizować profilu do rozmów."), false));
  assert.equal(fetchProfile.mock.callCount(), 2);
  assert.equal(effects.getAttribute("aria-checked"), "false");
});

it("keeps a newer color draft when retrying the refresh after saving a new preset", async (context) => {
  const countWrites = interruptedEffectRefresh(context);
  context.mock.method(globalThis, "fetch", async () => Response.json(null));
  render(<AvatarStudio />);
  const vertical = await screen.findByRole("button", { name: "Impuls pionowy" });
  await waitFor(() => assert.equal(vertical.matches(":disabled"), false));
  fireEvent.click(vertical);
  fireEvent.change(screen.getByLabelText("Nazwa efektu"), { target: { value: "Własny impuls" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz jako nowy efekt" }));
  await screen.findByRole("button", { name: "Odśwież ponownie" });

  fireEvent.click(screen.getByText("Ustawienia efektu"));
  const tint = screen.getByLabelText<HTMLInputElement>("Kolor efektu");
  fireEvent.change(tint, { target: { value: "#aa33aa" } });

  await retryLibraryRefresh();
  assert.equal(countWrites(), 1);
  assert.equal(screen.getByLabelText<HTMLInputElement>("Kolor efektu").value, "#aa33aa");
  assert.equal(vertical.getAttribute("aria-pressed"), "true");
  assert.ok(screen.getByRole("button", { name: "Własny impuls" }));
});

it("resets a published effect source without replacing its custom color", async (context) => {
  const countWrites = interruptedEffectRefresh(context);
  context.mock.method(globalThis, "fetch", async () => Response.json(sharedProfile()));
  render(<AvatarStudio />);
  const reset = await screen.findByRole("button", { name: "Przywróć domyślne źródło" });
  await waitFor(() => assert.equal(reset.matches(":disabled"), false));
  fireEvent.click(reset);
  fireEvent.click(screen.getByRole("button", { name: "Zapisz punkt dla modelu" }));

  await retryLibraryRefresh();
  assert.equal(countWrites(), 1);
  assert.ok(screen.getByText("Domyślne źródło efektu"));
  fireEvent.click(screen.getByText("Ustawienia efektu"));
  assert.equal(screen.getByLabelText<HTMLInputElement>("Kolor efektu").value, "#df420a");
});
