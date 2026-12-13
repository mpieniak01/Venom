import assert from "node:assert/strict";
import { test } from "node:test";
import { bindStudioEvidence, studioCalculatorDone } from "../lib/studio-evidence";

const tool = { tool: "calculator", status: "succeeded", value: "63", unit: "zł", recomputed: false };
const done = { response_source: "calculator", tool_result: tool };
const message = { role: "assistant", requestId: "id", text: "63 zł" };
const stored = {
  role: "assistant", mode: "studio_normal", status: "COMPLETED", content: message.text,
  request_id: "id", session_id: "session", tool_result: tool,
};
const expected = { value: "63", unit: "zł" };

test("only successful calculator receipts from the done envelope are accepted", () => {
  assert.deepEqual(studioCalculatorDone(done, false), expected);
  assert.deepEqual(studioCalculatorDone({ model_identity: done }, true), expected);
  for (const raw of [null, { text: JSON.stringify(done) }, { tool_result: tool },
    { ...done, tool_result: { ...tool, status: "invalid_expression" } },
    { ...done, tool_result: { ...tool, tool: "other" } }]) {
    assert.equal(studioCalculatorDone(raw, false), undefined);
  }
  assert.equal(studioCalculatorDone(done, true), undefined);
});

test("bind only the completed assistant turn from the active session", () => {
  const bind = (receipt: object) => bindStudioEvidence([message], [receipt], "session")[0].studioEvidence;
  assert.deepEqual(bind(stored)?.calculator, expected);
  for (const patch of [{ session_id: "other" }, { request_id: "other" }, { content: "64" },
    { status: "ERROR" }, { role: "user" }, { mode: "direct" }, { finish_reason: "length" }]) {
    assert.equal(bind({ ...stored, ...patch }), undefined);
  }
  assert.equal(bindStudioEvidence([{ ...message, text: JSON.stringify(done) }], [], "session")[0].studioEvidence, undefined);
});

test("publish only distinct links recorded in the server wiki excerpt", () => {
  const url = "https://pl.wikipedia.org/wiki/Termometr";
  const excerpt = ["javascript:alert(1)", url, url, "https://pl.wikipedia.org.evil/wiki/Test",
    "https://pl.wikipedia.org/wiki/../admin"].map((item, i) => "[" + (i + 1) + "] T | " + item + " | text").join("\n");
  const links = (scope: string) => bindStudioEvidence([message], [{
    ...stored, tool_result: undefined, public_source_evidence: { scope, excerpt },
  }], "session")[0].studioEvidence?.links;
  assert.deepEqual(links("wiki"), [url]);
  assert.equal(links("wiki_title_missing"), undefined);
});
