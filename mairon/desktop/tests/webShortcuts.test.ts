import assert from "node:assert/strict";
import { test } from "node:test";
import { loadWebShortcuts, saveWebShortcuts, webShortcut, webShortcutStorageKey } from "../src/webShortcuts.ts";

function store() {
  const data = new Map<string, string>();
  return { getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => { data.set(key, value); } };
}

test("browser shortcuts preserve exact routes, persist locally and can be removed", () => {
  const storage = store();
  const shortcut = webShortcut(" Browser bot ", "https://example.invalid/bot/fixture-42");
  assert.deepEqual(shortcut, { name: "Browser bot", href: "https://example.invalid/bot/fixture-42" });
  assert.deepEqual(webShortcut("Web entry", "https://example.invalid/"), { name: "Web entry", href: "https://example.invalid/" });
  if (!shortcut) throw new Error("expected valid fixture");
  saveWebShortcuts(storage, [shortcut]);
  assert.deepEqual(loadWebShortcuts(storage), [shortcut]);
  saveWebShortcuts(storage, []);
  assert.deepEqual(loadWebShortcuts(storage), []);
});

test("browser shortcuts reject unsafe or ambiguous links", () => {
  for (const href of ["example.invalid", "https:///missing-authority", "http://example.invalid",
    "file:///tmp/test", "javascript:alert(1)", "https://@example.invalid/", "https://x:y@example.invalid/",
    "https://example.invalid/?", "https://example.invalid/#", "https://example.invalid/a b",
    "https://example.invalid/a\\b", "https://example.invalid/a\nb"]) {
    assert.equal(webShortcut("Fixture", href), null, href);
  }
});

test("saved records are revalidated and duplicates filtered at read time", () => {
  const storage = store();
  const good = { name: "Fixture", href: "https://example.invalid/bot/fixture" };
  storage.setItem(webShortcutStorageKey, JSON.stringify([
    { name: "Bad", href: "file:///tmp/test" }, null, {}, good, { ...good, name: "Duplicate" },
  ]));
  assert.deepEqual(loadWebShortcuts(storage), [good]);
  storage.setItem(webShortcutStorageKey, "bad json");
  assert.deepEqual(loadWebShortcuts(storage), []);
});

test("loading saved shortcuts does not drop entries beyond the first twenty", () => {
  const storage = store();
  const saved = Array.from({ length: 21 }, (_, index) => ({
    name: `Fixture ${index + 1}`,
    href: `https://example.invalid/bot/${index + 1}`,
  }));
  saveWebShortcuts(storage, saved);
  assert.deepEqual(loadWebShortcuts(storage), saved);
});
