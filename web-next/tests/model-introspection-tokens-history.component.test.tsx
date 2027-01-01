import "./component-test-setup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { AnalysisResult } from "../components/inspector/model-introspection-dashboard-types";
import { IntrospectionAnswer, IntrospectionTokens } from "../components/inspector/model-introspection-tokens";
import { IntrospectionHistory } from "../components/inspector/model-introspection-history";

afterEach(cleanup);

function sample(prompt = "Co to jest?") {
  return {
    status: "completed",
    analysis: {
      provider: "ollama", model: "demo", runtime_label: "local endpoint hidden",
      prompt, response: "To gwiazda", chunk_count: 1, elapsed_ms: 12, events: [], timeline: [],
      logit_lens: {
        token_probabilities: [
          { token: "To", probability: 0.9, alternatives: [] },
          { token: " gwiazda", probability: 0.53, alternatives: [
            { token: " gwiazda", probability: 0.53 },
            { token: " planeta", probability: 0.13 },
            { token: " satelita", probability: 0.27 },
          ] },
        ],
      },
      stream_profile: { completion_tokens: 2, first_token_ms: null, tokens_per_second: 2.5 },
    },
  } satisfies AnalysisResult;
}

describe("Introspection token measurements", () => {
  it("keeps the original answer intact and orders the measured alternatives", () => {
    const run = sample();
    const { container, rerender } = render(<IntrospectionAnswer result={run} />);
    assert.equal(container.textContent, "To gwiazda");
    const chosen = screen.getByRole("button", { name: /gwiazda/ });
    fireEvent.click(chosen);
    assert.equal(chosen.getAttribute("aria-pressed"), "true");
    assert.match(container.textContent ?? "", /53%.*satelita.*27%.*planeta.*13%/);
    rerender(<IntrospectionAnswer result={{ ...run }} />);
    assert.equal(chosen.getAttribute("aria-pressed"), "true");
    assert.match(container.textContent ?? "", /53%.*satelita.*27%.*planeta.*13%/);
    fireEvent.click(chosen);
    assert.equal(container.textContent, "To gwiazda");
    fireEvent.click(screen.getByRole("button", { name: /To/ }));
    assert.match(container.textContent ?? "", /nie zwrócił innych/);
    rerender(<IntrospectionAnswer result={sample("Inne")} />);
    assert.equal(container.textContent, "To gwiazda");
  });

  it("distinguishes measured positions from the engine token count", () => {
    const run = sample();
    const { container, rerender } = render(<IntrospectionTokens result={run} />);
    assert.doesNotMatch(container.textContent ?? "", /zgłoszone przez silnik/);
    const stream_profile = { completion_tokens: 3, token_count_source: "upstream" as const };
    rerender(<IntrospectionTokens result={{ ...run, analysis: { ...run.analysis, stream_profile } }} />);
    assert.match(container.textContent ?? "", /Pozycje z prawdopodobieństwem 2 · Tokeny zgłoszone przez silnik 3/);
  });

  it("does not map mismatched tokens onto answer text or guess from streamed chunks", () => {
    const run = sample();
    run.analysis.response = "Zmieniony tekst";
    const { container, rerender } = render(<IntrospectionAnswer result={run} />);
    assert.equal(container.textContent, "Zmieniony tekst");
    assert.equal(screen.queryAllByRole("button").length, 0);
    rerender(<IntrospectionTokens result={run} />);
    assert.match(container.textContent ?? "", /różnią się/);
    assert.equal(screen.getAllByRole("button").length, 2);
    rerender(<IntrospectionTokens result={{ ...run, status: "running" }} />);
    assert.match(container.textContent ?? "", /po zakończeniu/);
    run.analysis.logit_lens.token_probabilities[0].probability = 1.4;
    rerender(<IntrospectionTokens result={run} />);
    assert.equal(screen.queryAllByRole("button").length, 0);
    assert.match(container.textContent ?? "", /logprobs/);
    rerender(<IntrospectionTokens result={null} />);
    assert.match(container.textContent ?? "", /Uruchom analizę/);
  });
});

describe("Introspection session history", () => {
  it("limits completed runs to ten, avoids duplicate selections, reuses and forgets prompts", () => {
    let reused = "";
    const history = (result: AnalysisResult | null) =>
      <IntrospectionHistory result={result} onReuse={(prompt) => { reused = prompt; }} />;
    const { container, rerender } = render(history(null));
    fireEvent.click(container.querySelector("summary")!);
    rerender(history({ ...sample(), status: "failed" }));
    assert.equal(screen.queryAllByRole("table").length, 0);
    for (let i = 1; i < 11; i++) rerender(history(sample("P" + i)));
    const last = sample("P11");
    rerender(history(last));
    rerender(history(last));
    const [main, compare] = screen.getAllByRole("combobox");
    const options = within(main).getAllByRole("option");
    assert.equal(options.length, 10);
    assert.match(options.at(-1)?.textContent ?? "", /P2$/);
    assert.equal(screen.getAllByRole("columnheader").length, 3);
    fireEvent.change(main, { target: { value: "10" } });
    assert.equal((compare as HTMLSelectElement).value, "11");
    fireEvent.change(compare, { target: { value: "0" } });
    assert.equal(screen.getAllByRole("columnheader").length, 2);
    fireEvent.click(screen.getByRole("button", { name: "Użyj pytania" }));
    assert.equal(reused, "P10");
    rerender(history({ ...sample(), status: "running" }));
    assert.equal(screen.getByRole("button", { name: "Użyj pytania" }).hasAttribute("disabled"), true);
    rerender(history(null));
    fireEvent.click(screen.getByRole("button", { name: "Wyczyść historię" }));
    rerender(history(null));
    assert.equal(screen.queryAllByRole("table").length, 0);
  });

  it("exports only allowed fields and keeps arbitrary Markdown as literal text", async (context) => {
    const files: Blob[] = [];
    context.mock.method(URL, "createObjectURL", (file: Blob) => {
      files.push(file);
      return "blob:test";
    });
    context.mock.method(HTMLAnchorElement.prototype, "click", () => {});
    const { container } = render(<IntrospectionHistory result={sample("prompt\r\n<img src='x'>")} onReuse={() => {}} />);
    fireEvent.click(container.querySelector("summary")!);
    fireEvent.click(screen.getByRole("button", { name: "Pobierz JSON" }));
    fireEvent.click(screen.getByRole("button", { name: "Pobierz Markdown" }));
    const json = await files[0].text();
    const [entry] = JSON.parse(json);
    assert.equal(entry.metrics.completion_tokens, 2);
    assert.equal(entry.metrics.first_token_ms, null);
    assert.equal(entry.metrics.mean_probability, 71.5);
    assert.doesNotMatch(json, /local endpoint hidden/);
    assert.match(await files[1].text(), /\n    <img src='x'>/);
  });
});
