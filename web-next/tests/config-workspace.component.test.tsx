import "./component-test-setup";
import assert from "node:assert/strict";
import { afterEach, it } from "node:test";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ConfigHome } from "../components/config/config-home";
import { PersonalityPanel } from "../components/config/personality-panel";
import { IntegrationMatrix } from "../components/cockpit/integration-matrix";
import { resetIntegrationInventory } from "../lib/integration-inventory";

const originalFetch = globalThis.fetch;
const originalDisable = process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS;
const writes: { path: string; body: unknown }[] = [];
const entry = { id: "core:openai", label: "OpenAI", scope: "external", kind: "api", location: "cloud", state: "configured", configuration: "configured", activation: "enabled", connectivity: "unknown", source: "configuration", reason_code: "not_probed", configuration_keys: ["OPENAI_API_KEY"], capabilities: [], access: [], resources: [], resource_count: null, active_resource_count: null };
function setup(
  search = "?tab=parameters",
  save: () => Response = () => Response.json({ status: "success", message: "saved", updated_keys: [], restart_required: ["backend"] }),
  runtimeOverrides: Record<string, string> = {},
) {
  window.history.replaceState({}, "", `/config${search}`);
  writes.length = 0;
  process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS = "true";
  globalThis.fetch = async (input, init) => {
    const path = String(input);
    if (init?.method === "POST") { writes.push({ path, body: JSON.parse(String(init.body ?? "{}")) }); return save(); }
    if (path.includes("api-map")) return Response.json({ schema_version: 2, integrations: [entry], internal_connections: [], external_connections: [] });
    if (path.includes("config/runtime")) return Response.json({ status: "success", config: { OPENAI_API_KEY: "********", LLM_MODEL_NAME: "baseline", AGENT_PERSONALITY_STYLE: "professional", AGENT_PERSONALITY_LANGUAGE: "pl", AGENT_PERSONALITY_PRESENCE: "face", AGENT_PERSONALITY_REPLY_LENGTH: "default", AGENT_PERSONALITY_REPLY_FORMAT: "default", AGENT_PERSONALITY_LEARN_FROM_CHAT: "false", ENABLE_IOT_BRIDGE: "false", RIDER_PI_HOST: "private-host", EXTRA_RUNTIME_KEY: "hiddenvalue", ...runtimeOverrides }, config_sources: {} });
    if (path.includes("runtime/status")) return Response.json({ status: "success", services: [] });
    if (path.includes("runtime/history")) return Response.json({ status: "success", history: [] });
    if (path.includes("storage")) return Response.json({ status: "success", items: [] });
    return Response.json({});
  };
}
afterEach(() => {
  cleanup(); resetIntegrationInventory(); globalThis.fetch = originalFetch;
  if (originalDisable === undefined) delete process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS; else process.env.NEXT_PUBLIC_DISABLE_WS_EVENTS = originalDisable;
  window.history.replaceState({}, "", "/");
});

it("preserves a parameter draft across tabs, saves only changed keys, and resets locally", async () => {
  setup(); render(<ConfigHome />);
  const section = await screen.findByRole("button", { name: /Tryb AI Konfiguracja/ });
  fireEvent.click(section);
  const model = await screen.findByRole("textbox", { name: "LLM_MODEL_NAME" });
  fireEvent.change(model, { target: { value: "edited" } });
  fireEvent.click(screen.getByRole("tab", { name: "Integracje i węzły" }));
  await screen.findByRole("heading", { name: "OpenAI" });
  fireEvent.click(screen.getByRole("tab", { name: "Parametry" }));
  assert.equal((screen.getByRole("textbox", { name: "LLM_MODEL_NAME" }) as HTMLInputElement).value, "edited");
  assert.equal(writes.length, 0);
  fireEvent.click(screen.getByRole("button", { name: "Zapisz konfigurację" }));
  await waitFor(() => assert.equal(writes.length, 1));
  assert.deepEqual(writes[0], { path: "/api/v1/config/runtime", body: { updates: { LLM_MODEL_NAME: "edited" } } });
  await screen.findByText("saved");
  await screen.findByText("Restart wymagany");
  fireEvent.change(screen.getByRole("textbox", { name: "LLM_MODEL_NAME" }), { target: { value: "discard" } });
  fireEvent.click(screen.getByRole("button", { name: "Resetuj" }));
  assert.equal((screen.getByRole("textbox", { name: "LLM_MODEL_NAME" }) as HTMLInputElement).value, "edited");
});

it("restores integration filters from URL and handles removed IDs without fabricating state", async () => {
  setup("?tab=apiMap&integration=core%3Aremoved&resource=old-device&scope=external&visibility=all"); render(<ConfigHome />);
  await screen.findByText(/Wybrana integracja nie jest już dostępna/);
  assert.equal((screen.getByLabelText("Widoczność") as HTMLSelectElement).value, "all");
  assert.equal((screen.getByLabelText("Typ") as HTMLSelectElement).value, "external");
  fireEvent.click(screen.getByRole("button", { name: /OpenAI/ }));
  assert.equal(new URLSearchParams(window.location.search).get("integration"), "core:openai");
  assert.equal(new URLSearchParams(window.location.search).get("resource"), null);
  const link = screen.getByRole("link", { name: "OPENAI_API_KEY" });
  assert.ok(link.getAttribute("href")?.includes("parameter=OPENAI_API_KEY"));
  assert.equal(link.getAttribute("href")?.includes("********"), false);
  act(() => { window.history.replaceState({}, "", "/config?tab=integrations&integration=core%3Aopenai&scope=internal"); window.dispatchEvent(new Event("popstate")); });
  await screen.findByText(/Wybrana integracja jest poza bieżącymi filtrami/);
  assert.ok(screen.getByRole("heading", { name: "OpenAI" }));
});

it("searches parameter names without exposing values and explains the independent IoT bridge", async () => {
  setup(); render(<ConfigHome />);
  await screen.findByRole("button", { name: /IoT Bridge/ });
  fireEvent.click(screen.getByRole("button", { name: /IoT Bridge/ }));
  assert.ok(screen.getByText(/Starszy mostek IoT używa RIDER_PI_/));
  const search = screen.getByRole("searchbox", { name: "Szukaj parametrów" });
  fireEvent.change(search, { target: { value: "hiddenvalue" } });
  assert.ok(screen.getByText("Brak parametrów dla wybranego filtra."));
  fireEvent.change(search, { target: { value: "EXTRA_RUNTIME_KEY" } });
  assert.ok(screen.getByLabelText("EXTRA_RUNTIME_KEY"));
  assert.equal(window.location.search.includes("hiddenvalue"), false);
  assert.equal(screen.getByLabelText("EXTRA_RUNTIME_KEY").getAttribute("type"), "password");
});

it("supports keyboard tab navigation and a safe unknown-tab fallback", async () => {
  setup("?tab=unknown"); render(<ConfigHome />);
  await screen.findByText("Nieznana zakładka. Wyświetlono Usługi.");
  const services = screen.getByRole("tab", { name: "Usługi" });
  fireEvent.keyDown(services, { key: "ArrowRight" });
  await screen.findByRole("button", { name: /Tryb AI Konfiguracja/ });
  assert.equal(screen.getByRole("tab", { name: "Parametry" }).getAttribute("aria-selected"), "true");
  fireEvent.keyDown(screen.getByRole("tab", { name: "Parametry" }), { key: "End" });
  assert.equal(screen.getByRole("tab", { name: "Uprawnienia" }).getAttribute("aria-selected"), "true");
  assert.equal(writes.length, 0);
});

it("uses inventory identities in cockpit instead of guessing integrations from service names", async () => {
  setup(); render(<IntegrationMatrix services={[{ name: "mysterious daemon", status: "online" }]} events={[]} />);
  const open = await screen.findByRole("link", { name: /OpenAI/ });
  assert.ok(open.getAttribute("href")?.includes("integration=core%3Aopenai"));
  assert.ok(!screen.queryByText("mysterious daemon"), "Unknown services should stay hidden");
  assert.equal(writes.length, 0);
});


it("passes fresh history data so framework URL listeners observe selection changes", async () => {
  setup("?tab=integrations&visibility=all");
  const push = window.history.pushState.bind(window.history);
  const received: unknown[] = [];
  window.history.replaceState({ __NA: true, tree: "existing framework state" }, "", window.location.href);
  window.history.pushState = (data, title, url) => { received.push(data); push(data, title, url); };
  try {
    render(<ConfigHome />);
    fireEvent.click(await screen.findByRole("button", { name: /OpenAI/ }));
    assert.deepEqual(received, [null]);
    assert.equal(new URLSearchParams(window.location.search).get("integration"), "core:openai");
  } finally {
    window.history.pushState = push;
  }
});

it("does not carry integration search into parameters and restores connection filters from URL", async () => {
  setup("?tab=integrations&integration=core%3Aopenai&q=OpenAI&source=cloud&status=unknown&protocol=https"); render(<ConfigHome />);
  await screen.findByRole("heading", { name: "OpenAI" });
  assert.equal((screen.getByLabelText("Źródło") as HTMLSelectElement).value, "cloud");
  assert.equal((screen.getByLabelText("Status") as HTMLSelectElement).value, "unknown");
  assert.equal((screen.getByLabelText("Protokół") as HTMLSelectElement).value, "https");
  fireEvent.click(screen.getByRole("tab", { name: "Parametry" }));
  assert.equal(new URLSearchParams(window.location.search).has("q"), false);
  await screen.findByRole("button", { name: /Tryb AI Konfiguracja/ });
  assert.equal((screen.getByRole("searchbox", { name: "Szukaj parametrów" }) as HTMLInputElement).value, "");
});

it("opens the personality tab from a legacy URL and saves only the edited preference", async () => {
  setup("?tab=parameters&parameter=AGENT_PERSONALITY_LANGUAGE");
  render(<ConfigHome />);
  const language = await screen.findByRole("combobox", { name: "Preferowany język" });
  await waitFor(() => assert.ok(document.activeElement === language, "The language selector should receive focus"));
  assert.equal(screen.getByRole("tab", { name: "Osobowość" }).getAttribute("aria-selected"), "true");
  fireEvent.change(language, { target: { value: "de" } });
  fireEvent.click(screen.getByRole("tab", { name: "Parametry" }));
  await screen.findByRole("searchbox", { name: "Szukaj parametrów" });
  assert.equal(new URLSearchParams(window.location.search).has("parameter"), false);
  assert.ok(!screen.queryByRole("button", { name: /Osobowość Venoma/ }), "Personality controls should stay in their tab");
  fireEvent.click(screen.getByRole("tab", { name: "Osobowość" }));
  assert.equal((screen.getByRole("combobox", { name: "Preferowany język" }) as HTMLSelectElement).value, "de");
  fireEvent.click(screen.getByRole("button", { name: "Zapisz konfigurację" }));
  await screen.findByText("Zapisano. Zmiany zaczną obowiązywać po restarcie backendu.");
  assert.deepEqual(writes, [{ path: "/api/v1/config/runtime", body: { updates: { AGENT_PERSONALITY_LANGUAGE: "de" } } }]);
});

it("keeps the personality draft after denial or validation error and restores defaults on explicit save", async () => {
  const responses = [
    () => Response.json({ detail: "access denied" }, { status: 403 }),
    () => Response.json({ status: "error", message: "validation failure", updated_keys: [] }),
    () => Response.json({ status: "success", updated_keys: [], restart_required: ["backend"] }),
  ];
  setup("?tab=personality", () => responses.shift()!());
  render(<ConfigHome />);
  const style = await screen.findByRole("combobox", { name: "Styl odpowiedzi" }) as HTMLSelectElement;
  fireEvent.click(screen.getByRole("button", { name: "Przywróć domyślne" }));
  assert.equal(style.value, "off");
  assert.equal(writes.length, 0);
  const save = screen.getByRole("button", { name: "Zapisz konfigurację" });
  fireEvent.click(save);
  await screen.findByText("Zapis profilu wymaga lokalnego dostępu administracyjnego.");
  assert.equal(style.value, "off");
  fireEvent.click(save);
  await screen.findByText("Nie udało się zapisać profilu. Zmiany są nadal w formularzu.");
  assert.equal(style.value, "off");
  fireEvent.click(save);
  await screen.findByText("Zapisano. Zmiany zaczną obowiązywać po restarcie backendu.");
  assert.deepEqual(writes[2].body, {
    updates: { AGENT_PERSONALITY_STYLE: "off", AGENT_PERSONALITY_LANGUAGE: "auto", AGENT_PERSONALITY_PRESENCE: "off" },
  });
});

it("saves response preferences and clears just the selected field", async () => {
  setup("?tab=personality", () => Response.json({ status: "success", restart_required: [] }));
  render(<ConfigHome />);
  const length = await screen.findByRole("combobox", { name: "Długość odpowiedzi" }) as HTMLSelectElement;
  const format = screen.getByRole("combobox", { name: "Format odpowiedzi" }) as HTMLSelectElement;
  const remembering = screen.getByRole("combobox", { name: "Zapamiętywanie z rozmowy" }) as HTMLSelectElement;
  assert.equal(remembering.value, "false");
  assert.equal(screen.getByRole("link", { name: "Otwórz Graf wiedzy" }).getAttribute("href"), "/brain");

  fireEvent.change(length, { target: { value: "short" } });
  fireEvent.change(format, { target: { value: "bullets" } });
  fireEvent.change(remembering, { target: { value: "true" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz konfigurację" }));
  await screen.findByText("Zapisano preferencje.");
  assert.deepEqual(writes[0].body, {
    updates: {
      AGENT_PERSONALITY_REPLY_LENGTH: "short",
      AGENT_PERSONALITY_REPLY_FORMAT: "bullets",
      AGENT_PERSONALITY_LEARN_FROM_CHAT: "true",
    },
  });

  fireEvent.change(format, { target: { value: "default" } });
  fireEvent.click(screen.getByRole("button", { name: "Zapisz konfigurację" }));
  await screen.findByText("Zapisano preferencje.");
  assert.deepEqual(writes[1].body, { updates: { AGENT_PERSONALITY_REPLY_FORMAT: "default" } });
  assert.equal(length.value, "short");
  assert.equal(remembering.value, "true");
});

it("refreshes preferences saved elsewhere when returning to the panel and keeps unsaved fields", async () => {
  const persisted = { AGENT_PERSONALITY_REPLY_FORMAT: "default" };
  setup("?tab=personality", undefined, persisted);
  render(<ConfigHome />);
  const length = await screen.findByRole("combobox", { name: "Długość odpowiedzi" }) as HTMLSelectElement;
  fireEvent.change(length, { target: { value: "short" } });
  fireEvent.click(screen.getByRole("tab", { name: "Parametry" }));
  persisted.AGENT_PERSONALITY_REPLY_FORMAT = "checklist";
  fireEvent.click(screen.getByRole("tab", { name: "Osobowość" }));
  const format = screen.getByRole("combobox", { name: "Format odpowiedzi" }) as HTMLSelectElement;
  await waitFor(() => assert.equal(format.value, "checklist"));
  assert.equal(length.value, "short");
  assert.equal(writes.length, 0);
});

it("keeps a successful personality save when an earlier refresh completes later", async () => {
  setup("?tab=personality", () => Response.json({ status: "success", restart_required: [] }));
  const fixture = globalThis.fetch;
  let loads = 0;
  let finishRefresh: (response: Response) => void = () => {};
  const oldRefresh = new Promise<Response>(resolve => { finishRefresh = resolve; });
  globalThis.fetch = async (input, init) => {
    if (String(input).endsWith("/config/runtime") && !init?.method && ++loads === 2) {
      return oldRefresh;
    }
    return fixture(input, init);
  };
  const panel = render(<PersonalityPanel active parameter={null} />);
  const length = await screen.findByRole("combobox", { name: "Długość odpowiedzi" }) as HTMLSelectElement;
  fireEvent.change(length, { target: { value: "short" } });
  panel.rerender(<PersonalityPanel active={false} parameter={null} />);
  panel.rerender(<PersonalityPanel active parameter={null} />);
  await waitFor(() => assert.equal(loads, 2));
  fireEvent.click(screen.getByRole("button", { name: "Zapisz konfigurację" }));
  await screen.findByText("Zapisano preferencje.");
  await act(async () => finishRefresh(Response.json({
    status: "success",
    config: {
      AGENT_PERSONALITY_STYLE: "professional",
      AGENT_PERSONALITY_LANGUAGE: "pl",
      AGENT_PERSONALITY_PRESENCE: "face",
      AGENT_PERSONALITY_REPLY_LENGTH: "default",
      AGENT_PERSONALITY_REPLY_FORMAT: "default",
      AGENT_PERSONALITY_LEARN_FROM_CHAT: "false",
    },
  })));
  assert.equal(length.value, "short");
  assert.equal(writes.length, 1);
});

it("retries a failed profile read without opening the editor or sending a write", async () => {
  setup("?tab=personality");
  const fixture = globalThis.fetch;
  let loads = 0;
  globalThis.fetch = async (input, init) => {
    if (String(input).endsWith("/config/runtime") && !init?.method && ++loads === 1) {
      return new Response(null, { status: 503 });
    }
    return fixture(input, init);
  };
  render(<ConfigHome />);
  await screen.findByRole("alert");
  assert.ok(!screen.queryByRole("combobox"), "The editor should stay closed until the read succeeds");
  fireEvent.click(screen.getByRole("button", { name: "Ponów odczyt" }));
  const savedLanguage = await screen.findByRole("combobox", { name: "Preferowany język" }) as HTMLSelectElement;
  assert.equal(savedLanguage.value, "pl");
  assert.equal(writes.length, 0);
});

it("selects the personality tab from the keyboard and restores a focused field from browser history", async () => {
  setup();
  render(<ConfigHome />);
  await screen.findByRole("searchbox", { name: "Szukaj parametrów" });
  fireEvent.keyDown(screen.getByRole("tab", { name: "Parametry" }), { key: "ArrowRight" });
  assert.equal(new URLSearchParams(window.location.search).get("tab"), "personality");
  await screen.findByRole("combobox", { name: "Styl odpowiedzi" });
  act(() => {
    window.history.replaceState({}, "", "/config?tab=parameters&parameter=AGENT_PERSONALITY_PRESENCE");
    window.dispatchEvent(new Event("popstate"));
  });
  const presence = screen.getByRole("combobox", { name: "Reakcja na obecność" });
  assert.ok(document.activeElement === presence, "Browser history should restore focus to the presence selector");
  assert.equal(writes.length, 0);
});
