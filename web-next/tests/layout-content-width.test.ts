import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

test("the content flex item can shrink within the sidebar viewport", () => {
  const source = readFileSync(new URL("../app/(console)/layout.tsx", import.meta.url), "utf8");
  const layout = source.split("\n").find(line => line.includes("lg:pl-[var(--sidebar-width)]"));
  assert.ok(layout?.includes("min-w-0"));
});

test("the shell does not create an unused vertical scroll container around sticky controls", () => {
  const layout = readFileSync(new URL("../app/(console)/layout.tsx", import.meta.url), "utf8");
  const css = readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
  assert.match(layout, /min-h-screen overflow-x-clip/);
  assert.doesNotMatch(layout, /min-h-screen overflow-x-hidden/);
  assert.match(css, /overflow-x: clip;/);
});

test("the toolbar wraps on desktop and fits one row on mobile", () => {
  const bar = readFileSync(new URL("../components/layout/top-bar.tsx", import.meta.url), "utf8");
  const actions = bar.match(/className="(flex min-w-0 flex-1[^"]+)"/)?.[1].split(" ");
  const row = bar.match(/className="(mr-auto flex w-full[^"]+)"/)?.[1].split(" ");

  for (const classes of [row, actions]) {
    assert.ok(classes);
    assert.ok(classes.includes("lg:flex-wrap"));
    assert.doesNotMatch(classes.join(" "), /(^| )flex-wrap( |$)/);
  }
});
