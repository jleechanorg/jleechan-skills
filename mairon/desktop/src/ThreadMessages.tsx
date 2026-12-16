import { Paperclip, Reply, LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { threadMedia } from "./api";
import { ChatLinkText } from "./ChatLinkText";
import { reactionChips } from "./chatState";
import type { ThreadAttachment, ThreadItem } from "./chatState";
import type { Reply as AttentionReply } from "./attention";
import {isSufficientlyVisible, readIntersectionThresholds} from "./attentionVisibility.ts";

function formatStamp(timestamp: number): string {
  const when = new Date(timestamp);
  const sameDay = when.toDateString() === new Date().toDateString();
  return new Intl.DateTimeFormat(undefined, {
    ...(sameDay ? {} : { month: "short", day: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  }).format(when);
}

function formatSize(size: number): string {
  if (size < 1024) return size + " bytes";
  if (size < 1024 * 1024) return (size / 1024).toFixed(1) + " KB";
  return (size / (1024 * 1024)).toFixed(1) + " MB";
}

function ThreadAttachmentView({
  lane,
  guid,
  attachment,
}: {
  lane: string;
  guid: string;
  attachment: ThreadAttachment;
}) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const inline = attachment.kind === "image" || attachment.kind === "video";
  useEffect(() => {
    if (!inline) return;
    let active = true;
    let created = "";
    setFailed(false);
    threadMedia(lane, guid, attachment.id)
      .then((blob) => {
        if (!active) return;
        created = URL.createObjectURL(blob);
        setUrl(created);
      })
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
      if (created) URL.revokeObjectURL(created);
      setUrl("");
    };
  }, [lane, guid, attachment.id, inline, attempt]);
  const download = () =>
    void threadMedia(lane, guid, attachment.id)
      .then((blob) => {
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = attachment.name || "attachment";
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(link.href), 10000);
      })
      .catch(() => setFailed(true));
  return (
    <div className="chat-media" data-testid="thread-attachment">
      {url && attachment.kind === "image" && (
        <img src={url} className="chat-media__image" alt={attachment.name || "Shared image"} onError={() => setFailed(true)} />
      )}
      {url && attachment.kind === "video" && (
        <video src={url} className="chat-media__video" controls onError={() => setFailed(true)} />
      )}
      {inline && !url && !failed && (
        <div className="chat-media__loading">
          <LoaderCircle size={15} />
          <span>Loading attachment</span>
        </div>
      )}
      {attachment.kind === "file" && (
        <div className="chat-media__file-metadata">
          <Paperclip size={16} aria-hidden="true" />
          <span className="chat-media__file-details">
            <strong className="chat-media__file-name">{attachment.name || "Received file"}</strong>
            <span className="chat-media__file-info">
              {attachment.mime || "application/octet-stream"}
              {attachment.size !== undefined ? " · " + formatSize(attachment.size) : ""}
            </span>
          </span>
          <button type="button" className="chat-thread__link" onClick={download}>
            Download
          </button>
        </div>
      )}
      {failed && (
        <div className="chat-media__failure">
          <span className="chat-media__error">Attachment unavailable.</span>
          <button type="button" onClick={() => (inline ? setAttempt(attempt + 1) : download())}>
            Retry
          </button>
        </div>
      )}
    </div>
  );
}

const TURN_LABEL: Record<string, string> = {
  pending: "Sent",
  uncertain: "Delivery unconfirmed",
  replied: "Sent",
};

export function ThreadMessages({
  items,
  retractedGUIDs,
  lane,
  laneName,
  onNavigate,
  attentionRoute,
  attentionScope,
  attentionActive = false,
  onVisibleReplies,
}: {
  items: ThreadItem[];
  retractedGUIDs?: readonly string[];
  lane: string;
  laneName: string;
  onNavigate?: () => void;
  attentionRoute?: string;
  attentionScope?: string;
  attentionActive?: boolean;
  onVisibleReplies?: (scope: string, replies: AttentionReply[]) => void;
}) {
  const replyByGUID = useRef(new Map(items.map((item) => [item.guid, item])));
  const retractedNow = useRef(new Set(retractedGUIDs));
  const callback = useRef(onVisibleReplies);
  const attentionContext = useRef({route: attentionRoute, scope: attentionScope, active: attentionActive});
  callback.current = onVisibleReplies;
  attentionContext.current = {route: attentionRoute, scope: attentionScope, active: attentionActive};
  replyByGUID.current = new Map(items.map((item) => [item.guid, item]));
  retractedNow.current = new Set(retractedGUIDs);
  useEffect(() => {
    if (!attentionActive || !attentionRoute || !attentionScope || !callback.current ||
        document.visibilityState !== "visible" || typeof IntersectionObserver === "undefined") return;
    const reported = new Set<string>();
    const first = document.querySelector<HTMLElement>('[data-testid="thread-item"][data-guid]');
    const root = first?.closest<HTMLElement>(".chat-thread__scroll") ?? null;
    const nodes = [...document.querySelectorAll<HTMLElement>('[data-testid="thread-item"][data-guid]')];
    const container = root?.getBoundingClientRect() ?? {left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight};
    const viewport = {left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight};
    const thresholds = readIntersectionThresholds(nodes.map((node) => node.getBoundingClientRect()), container, viewport);
    const observer = new IntersectionObserver((entries) => {
      const current = attentionContext.current;
      if (!current.active || current.route !== attentionRoute || current.scope !== attentionScope ||
          document.visibilityState !== "visible") return;
      const replies: AttentionReply[] = [];
      for (const entry of entries) {
        if (!entry.isIntersecting || !entry.target.isConnected) continue;
        const node = entry.target as HTMLElement;
        const currentContainer = root?.getBoundingClientRect() ?? container;
        if (!isSufficientlyVisible(node.getBoundingClientRect(), currentContainer, viewport)) continue;
        const guid = node.dataset.guid;
        if (!guid || reported.has(guid)) continue;
        const item = replyByGUID.current.get(guid);
        if (!item || item.from_me || item.retracted || retractedNow.current.has(guid)) continue;
        reported.add(guid);
        replies.push({route: current.route!, guid, ...(item.turn?.answers ? {turn: item.turn.answers} : {}), read: true});
      }
      if (replies.length && current.scope) callback.current?.(current.scope, replies);
    }, {root, threshold: thresholds});
    nodes.forEach((node) => observer.observe(node));
    return () => observer.disconnect();
  }, [attentionActive, attentionRoute, attentionScope, items]);

  const jump = (guid: string) => {
    onNavigate?.();
    document.querySelector(`.chat-thread__scroll [data-guid="${CSS.escape(guid)}"]`)?.scrollIntoView({ block: "center" });
  };
  const loaded = new Set(items.map((item) => item.guid));
  const retracted = new Set(retractedGUIDs);
  // The relay does not re-send a turn row when its answer arrives, so the answer row settles it.
  const answered = new Set(items.flatMap((item) => (item.turn?.answers ? [item.turn.answers] : [])));
  return (
    <>
      {items.map((item) => (
        <div key={item.turn && !item.turn.answers ? "t:" + item.turn.id : "g:" + item.guid} className="chat-exchange">
          <div
            className={"chat-message chat-message--" + (item.from_me ? "outgoing" : "incoming")}
            data-testid="thread-item"
            data-guid={item.guid}
            data-origin={item.origin}
          >
            {!item.from_me && (
              <div className="chat-message__sender">
                <div className="chat-avatar">{laneName.slice(0, 1).toUpperCase()}</div>
                <span>{laneName}</span>
              </div>
            )}
            {item.reply_to && !retracted.has(item.reply_to.guid) && (
              <button
                type="button"
                className="chat-message__quoted chat-message__quoted--link"
                data-testid="thread-quote"
                disabled={!loaded.has(item.reply_to.guid)}
                onClick={() => jump(item.reply_to!.guid)}
              >
                <span>
                  <Reply size={11} /> Replying to
                </span>
                <span className="chat-message__quoted-text">
                  {item.reply_to.excerpt ?? "Earlier message"}
                </span>
              </button>
            )}
            {item.retracted ? (
              <span className="chat-message__text chat-message__text--unsent">Message unsent</span>
            ) : (
              item.text && (
                <span className="chat-message__text">
                  {item.truncated ? item.text + "…" : <ChatLinkText text={item.text} />}
                </span>
              )
            )}
            {!item.retracted &&
              item.attachments.map((attachment) => (
                <ThreadAttachmentView key={attachment.id} lane={lane} guid={item.guid} attachment={attachment} />
              ))}
            {reactionChips(item).length > 0 && (
              <div className="chat-reactions" data-testid="thread-reactions">
                {reactionChips(item).map((chip) => (
                  <span
                    key={chip.emoji}
                    className={"chat-reaction" + (chip.mine ? " chat-reaction--mine" : "")}
                    aria-label={chip.count + " " + chip.emoji + (chip.mine ? ", including you" : "")}
                  >
                    {chip.emoji}
                    {chip.count > 1 ? " " + chip.count : ""}
                  </span>
                ))}
              </div>
            )}
            <div className="chat-message__meta">
              <span>{formatStamp(item.ts)}</span>
              {item.edited && !item.retracted && <span>Edited</span>}
              {item.turn?.id && !item.turn.answers && (
                <span className={"chat-state chat-state--" + (answered.has(item.turn.id) ? "replied" : item.turn.state)}>
                  {TURN_LABEL[answered.has(item.turn.id) ? "replied" : item.turn.state]}
                </span>
              )}
            </div>
          </div>
        </div>
      ))}
    </>
  );
}
