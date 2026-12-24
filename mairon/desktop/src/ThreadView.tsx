import { useEffect, useRef, useState } from "react";
import type { FocusEvent, FormEvent, KeyboardEvent } from "react";
import { ChatLinkText } from "./ChatLinkText";
import type { ReplyQuote, ThreadItem } from "./chatState";
import { NO_TARGET, threadNotice, threadReplyCountLabel } from "./threadSelection";
import type { ThreadSelection } from "./threadSelection";
import "./threadView.css";

function formatTime(ts: number): string {
  return new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" }).format(new Date(ts));
}

function excerpt(item: ThreadItem | null): string {
  if (!item || item.retracted || !item.text) return "this thread";
  return item.text.length > 40 ? item.text.slice(0, 40) + "…" : item.text;
}

function Row({ item, laneName, role }: { item: ThreadItem; laneName: string; role: "root" | "reply" }) {
  return (
    <li
      className={"thread-view__row thread-view__row--" + (item.from_me ? "outgoing" : "incoming")}
      data-testid={"thread-view-" + role}
      data-guid={item.guid}
    >
      <span className="thread-view__sender">{item.from_me ? "You" : laneName}</span>
      {item.retracted ? (
        <span className="thread-view__text thread-view__text--unsent">Message unsent</span>
      ) : (
        item.text && (
          <span className="thread-view__text">
            {item.truncated ? item.text + "…" : <ChatLinkText text={item.text} />}
          </span>
        )
      )}
      {!item.retracted && item.attachments.length > 0 && (
        <span className="thread-view__files">
          {item.attachments.map((file) => file.name || "Attachment").join(", ")}
        </span>
      )}
      <span className="thread-view__meta">
        {formatTime(item.ts)}
        {item.edited && !item.retracted ? " · Edited" : ""}
      </span>
    </li>
  );
}

// An isolated parent-and-replies view over the chat. It reads only rows the
// chat already loaded, keeps its own draft, and hands a reply to the owner
// with the original's existing reply target. It never sends by itself.
export function ThreadView({
  selection,
  laneName,
  target,
  onSend,
  onClose,
  onShowInChat,
  openingControl,
  draft,
  setDraft,
}: {
  selection: ThreadSelection;
  openingControl?: HTMLElement;
  draft: string;
  setDraft: (value: string, expected?: string) => void;
  laneName: string;
  target: ReplyQuote | null;
  // Resolves when the owner has handled the reply; a returned string replaces
  // the default status (for example when the reply was only saved).
  onSend: (text: string, target: ReplyQuote) => Promise<string | void>;
  onClose: () => void;
  onShowInChat?: (guid: string) => void;
}) {
  const panel = useRef<HTMLElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const opener = useRef<Element | null>(openingControl ?? null);
  const box = useRef<HTMLTextAreaElement>(null);
  const pending = useRef(false);
  const open = useRef(true);
  const close = useRef(onClose);
  close.current = onClose;
  const [sending, setSending] = useState(false);
  const [status, setStatus] = useState("");

  useEffect(() => {
    open.current = true;
    back.current?.focus();
    panel.current?.querySelector(".thread-view__rows")?.scrollTo({ top: 0 });
    // Escape closes the view wherever focus is, even if the browser dropped it
    // to the page body.
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      // The view consumes this Escape; the page's own Escape handling stays out.
      event.stopPropagation();
      if (!pending.current) close.current();
    };
    document.addEventListener("keydown", escape);
    return () => {
      open.current = false;
      document.removeEventListener("keydown", escape);
      // Return focus without moving the chat underneath.
      const previous = opener.current;
      const fallback = document.querySelector<HTMLElement>(".chat-composer__input");
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
      else fallback?.focus({ preventScroll: true });
    };
  }, []);

  // Keep focus inside the modal view: if it leaves (or falls to the body),
  // bring it back to Back without scrolling anything.
  const keepFocus = (event: FocusEvent<HTMLElement>) => {
    const next = event.relatedTarget;
    if (next instanceof Node && panel.current?.contains(next)) return;
    window.setTimeout(() => {
      if (!open.current || !panel.current) return;
      const active = document.activeElement;
      if (!active || !panel.current.contains(active)) back.current?.focus({ preventScroll: true });
    }, 0);
  };

  // After a reply settles, keep the writer in the thread composer, unless they
  // already moved focus somewhere else inside the view.
  const refocusComposer = () => {
    if (!open.current || !panel.current) return;
    const active = document.activeElement;
    const composer = panel.current.querySelector(".thread-view__composer");
    if (!active || active === document.body || !panel.current.contains(active) || composer?.contains(active))
      box.current?.focus({ preventScroll: true });
  };

  const keyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key !== "Tab" || !panel.current) return;
    const focusable = [...panel.current.querySelectorAll<HTMLElement>(
      "button:not([disabled]), textarea:not([disabled]), a[href]",
    )];
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const written = draft;
    const text = written.trim();
    if (!target || !text || pending.current) return;
    pending.current = true;
    setSending(true);
    setStatus("Sending reply…");
    try {
      const note = await onSend(text, target);
      setDraft("", written);
      setStatus(note || "Reply sent to the thread.");
    } catch (error) {
      setStatus((error as Error)?.message || "The reply wasn't sent. Your text is still here.");
    } finally {
      pending.current = false;
      setSending(false);
      // Move focus before the cleared draft disables Send under it.
      refocusComposer();
    }
  };

  const notice = threadNotice(selection);
  const { root, replies } = selection;
  const retainedDraft = !target && Boolean(draft);
  return (
    <div className="thread-view__layer">
      <div className="thread-view__backdrop" aria-hidden="true" onClick={() => { if (!pending.current) onClose(); }} />
      <section
        ref={panel}
        className="thread-view"
        role="dialog"
        aria-modal="true"
        aria-labelledby="thread-view-title"
        data-testid="thread-view"
        onKeyDown={keyDown}
        onBlur={keepFocus}
      >
        <header className="thread-view__header">
          <button ref={back} type="button" className="thread-view__back" aria-disabled={sending || undefined}
            onClick={() => { if (!pending.current) onClose(); }}>
            Back
          </button>
          <h2 id="thread-view-title">Thread</h2>
          <span className="thread-view__count">{threadReplyCountLabel(selection)}</span>
        </header>
        {notice && <p className="thread-view__notice" role="status">{notice}</p>}
        <ol className="thread-view__rows">
          {root && <Row item={root} laneName={laneName} role="root" />}
          {replies.map((item) => <Row key={item.guid} item={item} laneName={laneName} role="reply" />)}
        </ol>
        {root && onShowInChat && (
          <button type="button" className="thread-view__link" aria-disabled={sending || undefined}
            onClick={() => { if (!pending.current) onShowInChat(root.guid); }}>
            Show in chat
          </button>
        )}
        <form className="thread-view__composer" aria-busy={sending} onSubmit={(event) => void submit(event)}>
          {/* While a reply is in flight the controls are read-only, never
              disabled: disabling the focused control drops focus to the body. */}
          <textarea
            ref={box}
            aria-label="Reply in thread"
            placeholder={target ? "Reply to " + excerpt(root) : "Replies can't be sent here"}
            value={draft}
            disabled={!target && !retainedDraft}
            readOnly={sending || retainedDraft}
            maxLength={12000}
            onChange={(event) => setDraft(event.currentTarget.value)}
          />
          <button type="submit" disabled={!target || (!sending && !draft.trim())} aria-disabled={sending || undefined}>
            Send reply
          </button>
          <span className="thread-view__status" role="status">{target ? status : retainedDraft
            ? "This reply can’t be sent from this thread. Your draft is here to copy."
            : NO_TARGET}</span>
        </form>
      </section>
    </div>
  );
}
