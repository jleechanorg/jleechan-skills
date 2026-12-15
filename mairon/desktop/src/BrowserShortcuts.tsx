import { useId, useState } from "react";
import { loadWebShortcuts, saveWebShortcuts, webShortcut, webShortcutLimit } from "./webShortcuts";
import type { WebShortcut } from "./webShortcuts";

export function BrowserShortcuts() {
  const base = useId();
  const [shortcuts, setShortcuts] = useState(() => {
    try { return loadWebShortcuts(localStorage); }
    catch { return []; }
  });
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [error, setError] = useState("");
  const candidate = webShortcut(name, address);
  const canAdd = candidate && shortcuts.length < webShortcutLimit &&
    !shortcuts.some(({ href }) => candidate.href === href);

  function save(next: WebShortcut[]) {
    try {
      saveWebShortcuts(localStorage, next);
      setShortcuts(next);
      setError("");
      return true;
    } catch {
      setError("Couldn't save browser shortcuts on this device.");
      return false;
    }
  }

  return (
    <details className="chat-web-shortcuts">
      <summary>Browser shortcuts</summary>
      <section className="chat-web-shortcuts__panel" aria-label="Browser shortcuts">
        <p>
          Links open outside Mairon in your default handler. Mairon cannot tell whether the page loaded or you signed in,
          and shortcuts never send or sync messages.
        </p>
        {shortcuts.length > 0 && <ul>{shortcuts.map(({ name: label, href }) => (
          <li key={href}>
            <a href={href} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">
              {label} <small>{new URL(href).host}</small>
            </a>
            <button type="button" aria-label={`Remove ${label}`} onClick={() => save(shortcuts.filter(item => item.href !== href))}>
              Remove
            </button>
          </li>
        ))}</ul>}
        <form onSubmit={event => {
          event.preventDefault();
          if (canAdd && save([...shortcuts, candidate])) { setName(""); setAddress(""); }
        }}>
          <label htmlFor={`${base}-name`}>Name</label>
          <input id={`${base}-name`} value={name} maxLength={60} onChange={event => setName(event.target.value)} />
          <label htmlFor={`${base}-address`}>HTTPS address</label>
          <input id={`${base}-address`} type="url" value={address} maxLength={2048} onChange={event => setAddress(event.target.value)} />
          <small>Use the web chat link without credentials, query parameters, or a fragment.</small>
          <button type="submit" disabled={!canAdd}>Add shortcut</button>
          {error && <p role="alert">{error}</p>}
        </form>
      </section>
    </details>
  );
}
