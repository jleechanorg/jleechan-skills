import React, {useCallback, useEffect, useMemo, useRef, useState} from "react";
import {chat} from "./api";
import {appRows, collectAppHistory, AppHistoryChanged} from "./appHistory";
import type {AppEntry, AppHistorySnapshot, AppSide} from "./appHistory";

type Reply = {id: string; side: AppSide};
type ReplyMenu = Reply & {x: number; y: number; target: HTMLParagraphElement};
type Receipt = {id: string; revision: string; state: "pending" | "replied" | "uncertain" | "removed"};
type Failure = Error & {status?: number; notSent?: boolean};
const pendingKey = "mairon.desktop.app-history.pending.v1";
const bareID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
function pendingFor(revision: string): string | null {
  try {
    const value = JSON.parse(localStorage.getItem(pendingKey) ?? "null");
    if (value?.revision === revision && typeof value.id === "string" && bareID.test(value.id)) return value.id;
    if (value) localStorage.removeItem(pendingKey);
  } catch { /* No stored request established. */ }
  return null;
}

export function AppConversation({revision, active, connected, refreshKey, reconnect}: {
  revision: string; active: boolean; connected: boolean; refreshKey: number; reconnect: () => void;
}) {
  const [entries, setEntries] = useState<AppEntry[]>([]);
  const [draft, setDraft] = useState("");
  const [reply, setReply] = useState<Reply | null>(null);
  const [replyMenu, setReplyMenu] = useState<ReplyMenu | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [blocked, setBlocked] = useState(false);
  const [confirm, setConfirm] = useState<string | null>(null);
  const [pending, setPending] = useState<string | null>(() => pendingFor(revision));
  const [phase, setPhase] = useState<"loading" | "ready" | "offline">("loading");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const rows = useMemo(() => connected ? appRows(entries) : [], [connected, entries]);
  const target = connected ? entries.find(row => row.id === reply?.id && row.state === "accepted") : undefined;
  const excerpt = reply?.side === "reply_id" ? target?.answer : target?.text;
  const activeRef = useRef(active && connected); activeRef.current = active && connected;
  const operation = useRef(false), alive = useRef(true), scanning = useRef<AbortController | null>(null);
  const historySnapshot = useRef<AppHistorySnapshot | null>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  const inMemorySubmission = useRef<{id: string; text: string} | null>(null);
  const generation = useRef(0);
  const scope = useMemo(() => ({lane: "instinct", revision}), [revision]);

  const invalidate = useCallback(() => {
    generation.current++;
    scanning.current?.abort(); scanning.current = null;
  }, []);
  const refresh = useCallback(async () => {
    if (!activeRef.current || operation.current || scanning.current) return;
    const controller = new AbortController(); scanning.current = controller;
    const check = () => alive.current && activeRef.current && !controller.signal.aborted && scanning.current === controller;
    const fence = generation.current;
    try {
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const snapshot = await collectAppHistory(revision, (cursor) => chat({op: "app_history", ...scope,
            ...(cursor ? {cursor} : {})}, controller.signal), () => check() && fence === generation.current,
            historySnapshot.current);
          if (check() && fence === generation.current) {
            historySnapshot.current = snapshot; setEntries(snapshot.entries); setPhase("ready");
          }
          return;
        } catch (error) {
          if (!check() || fence !== generation.current) return;
          historySnapshot.current = null;
          setEntries([]);
          if (attempt === 0 && ((error as Failure).status === 409 || error instanceof AppHistoryChanged)) continue;
          setPhase("offline"); return;
        }
      }
    } finally { if (scanning.current === controller) scanning.current = null; }
  }, [revision, scope]);

  const reconcile = useCallback(async () => {
    if (!activeRef.current || !pending || operation.current) return;
    const fence = generation.current;
    try {
      const status = await chat<Receipt>({op: "status", ...scope, id: pending});
      if (!alive.current || !activeRef.current || fence !== generation.current ||
          status.id !== pending || status.revision !== revision) return;
      if (["pending", "replied", "removed"].includes(status.state)) {
        localStorage.removeItem(pendingKey); setPending(null);
        const sent = inMemorySubmission.current;
        if (sent?.id === pending) setDraft(value => value === sent.text ? "" : value);
        inMemorySubmission.current = null;
        setNotice(status.state === "removed" ? "That message has been removed." : "The relay confirmed receipt.");
        void refresh();
      }
    } catch { /* Neither a timeout nor an absent status proves the request unsent. */ }
  }, [pending, scope, revision, refresh]);

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; invalidate(); };
  }, [invalidate]);
  useEffect(() => {
    if (!active || !connected) {
      invalidate(); historySnapshot.current = null; setConfirm(null); setEntries([]); setPhase(active ? "offline" : "loading"); return;
    }
    void refresh(); void reconcile();
    const resume = () => { if (!document.hidden) { void refresh(); void reconcile(); } };
    const offline = () => { invalidate(); historySnapshot.current = null; setEntries([]); setPhase("offline"); };
    window.addEventListener("online", resume); window.addEventListener("offline", offline);
    document.addEventListener("visibilitychange", resume);
    return () => {
      window.removeEventListener("online", resume); window.removeEventListener("offline", offline);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [active, connected, refreshKey, refresh, reconcile, invalidate]);
  useEffect(() => {
    if (connected && reply && phase === "ready" && !excerpt) { setReply(null); setBlocked(true); }
  }, [connected, reply, phase, excerpt]);

  const canReply = active && connected && phase === "ready";
  useEffect(() => {
    if (!replyMenu) return;
    const entry = entries.find(entry => entry.id === replyMenu.id && entry.state === "accepted");
    if (!canReply || !(replyMenu.side === "reply_id" ? entry?.answer : entry?.text)) {
      setReplyMenu(null); return;
    }
    function outside(event: PointerEvent) {
      if (!(event.target instanceof Node) || !menuRef.current?.contains(event.target)) setReplyMenu(null);
    }
    function dismiss() { setReplyMenu(null); }
    document.addEventListener("pointerdown", outside);
    window.addEventListener("resize", dismiss);
    window.addEventListener("scroll", dismiss, true);
    return () => {
      document.removeEventListener("pointerdown", outside);
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("scroll", dismiss, true);
    };
  }, [canReply, entries, replyMenu]);

  function openReplyMenu(event: React.MouseEvent<HTMLParagraphElement>, entry: AppEntry, side: AppSide) {
    if (!canReply || entry.state !== "accepted" || !(side === "reply_id" ? entry.answer : entry.text)) return;
    event.preventDefault();
    setReplyMenu({id: entry.id, side, target: event.currentTarget,
      x: Math.max(4, Math.min(event.clientX, window.innerWidth - 108)),
      y: Math.max(4, Math.min(event.clientY, window.innerHeight - 50))});
  }
  function choose(id: string, side: AppSide) {
    setReplyMenu(null);
    const entry = entries.find(value => value.id === id && value.state === "accepted");
    if (!canReply || !(side === "reply_id" ? entry?.answer : entry?.text)) return;
    setReply({id, side}); setBlocked(false); editor.current?.focus();
  }
  async function send() {
    if (!connected || operation.current || pending || blocked || !draft.trim() || phase !== "ready" || (reply && !excerpt)) return;
    const id = crypto.randomUUID(), text = draft, selected = reply;
    try { localStorage.setItem(pendingKey, JSON.stringify({id, revision})); }
    catch { setNotice("Could not save a receipt ID. Nothing was sent."); return; }
    operation.current = true; setBusy(true); invalidate();
    inMemorySubmission.current = {id, text};
    const fence = generation.current;
    setPending(id); setNotice("");
    const current = () => alive.current && activeRef.current && generation.current === fence;
    try {
      const result = await chat<Receipt>({op:"app_send", ...scope, id, text,
        ...(selected ? {reply_to:{lane:"instinct", kind:selected.side,
          id:selected.side === "reply_id" ? selected.id + ":reply" : selected.id}} : {})});
      if (!current() || result.id !== id || result.revision !== revision) return;
      if (result.state === "pending" || result.state === "replied") {
        localStorage.removeItem(pendingKey); setPending(null);
        setDraft(value => value === text ? "" : value); setReply(null); inMemorySubmission.current = null;
      } else setNotice("Receipt uncertain. Check status; this message will not be resent.");
    } catch (error) {
      if (!current()) return;
      if ((error as Failure).notSent) {
        localStorage.removeItem(pendingKey); setPending(null);
        inMemorySubmission.current = null;
        if (selected) { setReply(null); setBlocked(true); }
        setNotice("Not sent. Review the conversation and try again deliberately.");
      } else setNotice("Receipt uncertain. Check status; this message will not be resent.");
    } finally {
      operation.current = false;
      if (alive.current) { setBusy(false); if (activeRef.current) void refresh(); }
    }
  }
  async function remove(id: string) {
    if (!connected || operation.current || !id || phase !== "ready") return;
    operation.current = true; setBusy(true); invalidate();
    const fence = generation.current;
    historySnapshot.current = null; setConfirm(null); setEntries([]); setPhase("loading");
    if (reply?.id === id) { setReply(null); setBlocked(true); }
    try {
      const result = await chat<Receipt>({op:"app_remove", ...scope, id});
      if (alive.current && activeRef.current && generation.current === fence &&
          result.revision === revision && result.id === id && result.state === "removed") setNotice("Removed from Mairon.");
    } catch {
      if (alive.current && activeRef.current && generation.current === fence) setNotice("Removal was not confirmed. Refreshing the conversation.");
    } finally {
      operation.current = false;
      if (alive.current) { setBusy(false); if (activeRef.current) void refresh(); }
    }
  }

  return <section hidden={!active} className="app-history" aria-label="Saved Mairon conversation">
    <p className="app-history__notice">Saved on the paired Mac. Removing here leaves Messages unchanged. Unsending in Messages leaves this copy here.</p>
    <div className="app-history__tools"><button type="button" disabled={busy} onClick={() => {if (!connected) reconnect(); else {void refresh(); void reconcile();}}}>Refresh Mairon history</button></div>
    {(!connected || phase !== "ready") && <p role="status">{!connected || phase === "offline" ? "Needs a connection to show saved Mairon history." : "Loading Mairon history…"}</p>}
    {notice && <p role="status">{notice}</p>}
    {pending && <p role="status">Checking a saved receipt ID. No automatic resend. <button type="button" onClick={() => void reconcile()}>Check receipt</button></p>}
    {connected && phase === "ready" && !rows.length && <p>No saved Mairon messages yet.</p>}
    <div className="app-history__rows" aria-label="Mairon messages">
      {rows.map(({entry, depth, unavailableParent}) => <article data-testid="app-history-turn" data-entry={entry.id}
          data-depth={depth} key={entry.id} style={{marginInlineStart:`${depth * 0.85}rem`}}>
        {unavailableParent ? <small>Parent unavailable</small> : entry.parent_id && <small>{entry.parent_kind === "reply_id" ? "Reply to answer" : "Reply to your message"}</small>}
        {entry.state === "removed" ? <p>Message removed</p> : <>
          <p tabIndex={-1} onContextMenu={event => openReplyMenu(event, entry, "message_id")}><strong>You</strong> {entry.text}</p>
          <button type="button" aria-label={`Reply to your message: ${entry.text?.slice(0, 80)}`} onClick={() => choose(entry.id,"message_id")}>Reply</button>
          <button type="button" aria-label={`Remove message: ${entry.text?.slice(0, 80)}`} onClick={() => setConfirm(entry.id)}>Remove</button>
          {entry.answer && <><p tabIndex={-1} onContextMenu={event => openReplyMenu(event, entry, "reply_id")}><strong>Instinct</strong> {entry.answer}</p>
            <button type="button" aria-label={`Reply to answer: ${entry.answer.slice(0, 80)}`} onClick={() => choose(entry.id,"reply_id")}>Reply to answer</button></>}
        </>}
      </article>)}
    </div>
    {canReply && replyMenu && <div ref={menuRef} className="app-history__reply-menu" role="menu" aria-label="Message actions"
      style={{left: replyMenu.x, top: replyMenu.y}} onKeyDown={event => {
        if (event.key === "Escape") { event.preventDefault(); setReplyMenu(null); replyMenu.target.focus({preventScroll:true}); }
        if (event.key === "Tab") setReplyMenu(null);
      }}>
      <button type="button" autoFocus role="menuitem" onClick={() => choose(replyMenu.id, replyMenu.side)}>Reply</button>
    </div>}
    {confirm && <div role="alertdialog" aria-modal="true" aria-label="Remove from Mairon?" className="app-history__confirm">
      <p>Remove the message and any answer from Mairon on paired clients? The Messages copy is unchanged.</p>
      <button type="button" autoFocus onClick={() => setConfirm(null)}>Cancel</button>
      <button type="button" onClick={() => void remove(confirm)}>Remove from Mairon</button>
    </div>}
    <form onSubmit={event => { event.preventDefault(); void send(); }}>
      {excerpt && <div className="app-history__target"><small>{reply?.side === "reply_id" ? "Reply to answer" : "Reply to your message"}</small><p>{excerpt}</p>
        <button type="button" onClick={() => setReply(null)}>Clear reply target</button></div>}
      {blocked && <div role="status">The reply target is no longer available. Your draft is still here.
        <button type="button" onClick={() => {setBlocked(false); editor.current?.focus();}}>Write as a new message</button></div>}
      <textarea ref={editor} aria-label="Write in Mairon" maxLength={12000} value={draft} onChange={e => setDraft(e.target.value)} />
      <button type="submit" disabled={!connected || phase !== "ready" || busy || !!pending || blocked || !draft.trim() || (!!reply && !excerpt)}>Send in Mairon</button>
    </form>
  </section>;
}
