export const webShortcutStorageKey = "mairon.browser-shortcuts.v1";
export const webShortcutLimit = 20;
export type WebShortcut = { name: string; href: string };
type ShortcutStorage = Pick<Storage, "getItem" | "setItem">;

export function webShortcut(name: string, address: string): WebShortcut | null {
  const label = name.trim();
  const value = address.trim();
  // Don't let URL's permissive parsing repair a missing authority or strip input.
  const authority = /^https:\/\/([^/?#]+)/i.exec(value)?.[1];
  if (!label || label.length > 60 || /[\x00-\x1f\x7f]/.test(label) ||
      !authority || authority.includes("@") || value.length > 2048 ||
      /[\s\x00-\x1f\x7f\\?#]/u.test(value)) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== "https:" || !url.hostname || url.username || url.password) return null;
    return { name: label, href: url.href };
  } catch {
    return null;
  }
}

export function loadWebShortcuts(storage: ShortcutStorage): WebShortcut[] {
  try {
    const data: unknown = JSON.parse(storage.getItem(webShortcutStorageKey) ?? "[]");
    if (!Array.isArray(data)) return [];
    const shortcuts = new Map<string, WebShortcut>();
    for (const item of data.slice(0, webShortcutLimit)) {
      if (typeof item?.name !== "string" || typeof item?.href !== "string") continue;
      const shortcut = webShortcut(item.name, item.href);
      if (shortcut && !shortcuts.has(shortcut.href)) shortcuts.set(shortcut.href, shortcut);
    }
    return [...shortcuts.values()];
  } catch {
    return [];
  }
}

export function saveWebShortcuts(storage: ShortcutStorage, shortcuts: WebShortcut[]): void {
  storage.setItem(webShortcutStorageKey, JSON.stringify(shortcuts));
}
