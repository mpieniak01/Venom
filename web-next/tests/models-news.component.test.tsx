import assert from "node:assert/strict";
import { test } from "node:test";
import { act, renderHook, waitFor } from "@testing-library/react";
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

test("refresh failures retain uncached entries and reopening starts a visible request", async (t) => {
    const key = "models-blog-hf-pl";
    const originalFetch = globalThis.fetch;
    const reopened = Promise.withResolvers<Response>();
    const requests = [
        () => Response.json({ items: [{ title: "Latest entry" }], error: "translation unavailable" }),
        () => Response.json({ items: [], error: "provider unavailable", stale: true }),
        () => { throw new Error("offline"); },
        () => reopened.promise,
    ];
    window.localStorage.setItem(key, JSON.stringify({ items: [{ title: "Older entry" }] }));
    globalThis.fetch = async (input) => {
        const url = new URL(String(input), window.location.origin);
        if (url.searchParams.get("type") === "papers") return Response.json({ items: [] });
        return requests.shift()!();
    };
    t.after(() => {
        globalThis.fetch = originalFetch;
        window.localStorage.removeItem(key);
        window.localStorage.removeItem("models-papers-hf-pl");
    });

    const { result, rerender, unmount } = renderHook(({ visible }) => useNews(visible), {
        initialProps: { visible: true },
    });
    t.after(unmount);

    await waitFor(() => assert.equal(result.current.newsHf.error, "translation unavailable"));
    assert.equal(result.current.newsHf.items[0]?.title, "Latest entry");
    assert.match(window.localStorage.getItem(key) ?? "", /Older entry/);

    act(() => result.current.refreshNews());
    await waitFor(() => assert.equal(result.current.newsHf.error, "provider unavailable"));
    assert.equal(result.current.newsHf.items[0]?.title, "Latest entry");

    window.localStorage.removeItem(key);
    act(() => result.current.refreshNews());
    await waitFor(() => assert.equal(result.current.newsHf.error, "offline"));
    assert.equal(result.current.newsHf.items[0]?.title, "Latest entry");

    rerender({ visible: false });
    rerender({ visible: true });
    assert.equal(result.current.newsHf.loading, true);
    assert.equal(result.current.newsHf.error, null);
    assert.equal(result.current.newsHf.items[0]?.title, "Latest entry");

    reopened.resolve(Response.json({ items: [{ title: "New entry" }] }));
    await waitFor(() => assert.equal(result.current.newsHf.items[0]?.title, "New entry"));
    assert.equal(result.current.newsHf.loading, false);
});

test("successful entries remain visible when browser storage is full", async (t) => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async () => Response.json({ items: [{ title: "New entry" }] });
    t.after(() => { globalThis.fetch = originalFetch; });
    t.mock.method(Object.getPrototypeOf(window.localStorage) as Storage, "setItem", () => {
        throw new window.DOMException("storage full", "QuotaExceededError");
    });

    const { result, unmount } = renderHook(() => useNews(true));
    t.after(unmount);
    await waitFor(() => assert.equal(result.current.newsHf.items[0]?.title, "New entry"));
    assert.equal(result.current.newsHf.loading, false);
    assert.ok(!result.current.newsHf.error);
});
