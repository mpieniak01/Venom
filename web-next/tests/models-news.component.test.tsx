import assert from "node:assert/strict";
import { test } from "node:test";
import { renderHook, waitFor } from "@testing-library/react";
import { useNews } from "../components/models/hooks/use-news";

test("opening News in Polish replaces previously stored English feeds without a click", async (t) => {
    const keys = ["models-blog-hf-pl", "models-papers-hf-pl"];
    for (const key of keys) {
        window.localStorage.setItem(key, JSON.stringify({ items: [{ title: "English title" }] }));
    }
    const originalFetch = globalThis.fetch;
    const requested: string[] = [];
    globalThis.fetch = async (input) => {
        const url = new URL(String(input), window.location.origin);
        assert.equal(url.searchParams.get("lang"), "pl");
        const kind = url.searchParams.get("type") ?? "";
        requested.push(kind);
        return Response.json({ items: [{ title: kind === "papers" ? "Publikacja po polsku" : "Nowość po polsku" }] });
    };
    t.after(() => {
        globalThis.fetch = originalFetch;
        for (const key of keys) window.localStorage.removeItem(key);
    });

    const { result, rerender, unmount } = renderHook(({ visible }) => useNews(visible), {
        initialProps: { visible: false },
    });
    t.after(unmount);
    assert.deepEqual(requested, []);
    rerender({ visible: true });

    await waitFor(() => {
        assert.equal(result.current.newsHf.items[0]?.title, "Nowość po polsku");
        assert.equal(result.current.papersHf.items[0]?.title, "Publikacja po polsku");
    });
    assert.deepEqual(requested.sort(), ["blog", "papers"]);
    for (const key of keys) assert.doesNotMatch(window.localStorage.getItem(key) ?? "", /English title/);
});
