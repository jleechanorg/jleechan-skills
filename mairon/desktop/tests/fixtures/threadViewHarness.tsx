// Loopback harness for browser_thread_view.py. Synthetic rows only; it makes
// no request and never sends: a thread reply is recorded in window.__threadSends,
// and one whose text contains "fail" is refused after the same delay.
import { useState } from "react";
import { createRoot } from "react-dom/client";
import { ThreadView } from "../../src/ThreadView";
import { selectThread } from "../../src/threadSelection";
import type { ReplyQuote, ThreadItem } from "../../src/chatState";

declare global {
  interface Window { __threadSends: { text: string; target: ReplyQuote }[] }
}
window.__threadSends = [];

const BASE = Date.UTC(2026, 11, 17, 18, 0);
const row = (guid: string, minute: number, text: string, parent: string | null, fromMe = false): ThreadItem => ({
  guid, ts: BASE + minute * 60000, from_me: fromMe, text,
  reply_to: parent ? { guid: parent, excerpt: "Synthetic quote of " + parent } : null,
  reactions: [], attachments: [], edited: false, retracted: false, origin: "external", turn: null,
});
const filler = Array.from({ length: 30 }, (_, i) => row("g-fill-" + i, i, "Synthetic filler message " + (i + 1), null));
const ITEMS: ThreadItem[] = [
  ...filler,
  row("g-root", 40, "Synthetic original: should the demo move to Friday?", null),
  row("g-other", 41, "Synthetic unrelated message in the main chat", null),
  row("g-r1", 42, "Synthetic reply one: Friday works", "g-root", true),
  row("g-native", 43, "Synthetic native-only message", null),
  row("g-r2", 44, "Synthetic reply two: and the room is free", "g-root"),
  row("g-r3", 45, "Synthetic nested reply to reply one", "g-r1"),
  row("g-n1", 46, "Synthetic reply to the native-only message", "g-native"),
  row("g-orphan", 47, "Synthetic reply whose original is not loaded", "g-gone"),
  row("g-o1", 48, "Synthetic reply to that reply", "g-orphan", true),
  ...Array.from({ length: 12 }, (_, i) => row("g-tail-" + i, 50 + i, "Synthetic later message " + (i + 1), null)),
];
// Only the first thread has a verified reply target from the existing quote path.
const TARGETS: Record<string, ReplyQuote> = {
  "g-root": { lane: "mac", kind: "message_id", id: "m-root", revision: "rev-mac-1",
    text: "Synthetic original: should the demo move to Friday?" },
};

function Harness() {
  const [open, setOpen] = useState<{guid: string; opener: HTMLButtonElement} | null>(null);
  const [threadDraft, setThreadDraft] = useState("");
  const [main, setMain] = useState("Main composer draft stays put");
  const selection = open ? selectThread(ITEMS, open.guid) : null;
  const target = selection?.root && !selection.root.reply_to ? TARGETS[selection.root.guid] ?? null : null;
  return (
    <div className="mairon-chat harness">
      <ol className="harness__list" data-testid="main-list">
        {ITEMS.map((item) => (
          <li key={item.guid} className="harness__row" data-guid={item.guid}>
            {item.reply_to && (
              <button type="button" className="chat-message__quoted--link" data-testid="thread-quote"
                onClick={(event) => { setThreadDraft(""); setOpen({guid: item.guid, opener: event.currentTarget}); }}>
                Replying to {item.reply_to.excerpt}
              </button>
            )}
            <span>{item.text}</span>
          </li>
        ))}
      </ol>
      <textarea className="chat-composer__input" aria-label="Write a message" value={main}
        onChange={(event) => setMain(event.currentTarget.value)} />
      {selection && (
        <ThreadView
          selection={selection}
          openingControl={open?.opener}
          draft={threadDraft}
          setDraft={(value, expected) => setThreadDraft(old => expected !== undefined && old !== expected ? old : value)}
          laneName="Mac"
          target={target}
          onClose={() => setOpen(null)}
          onShowInChat={(guid) => {
            setOpen(null);
            document.querySelector('[data-guid="' + guid + '"]')?.scrollIntoView({ block: "center" });
          }}
          onSend={(text, replyTarget) => new Promise((resolve, reject) => {
            // A reply whose text asks to fail is refused and never recorded.
            if (/fail/i.test(text)) {
              window.setTimeout(() => reject(new Error("Synthetic refusal: the reply wasn't sent. Your text is still here.")), 400);
              return;
            }
            window.__threadSends.push({ text, target: replyTarget });
            window.setTimeout(resolve, 400);
          })}
        />
      )}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<Harness />);
