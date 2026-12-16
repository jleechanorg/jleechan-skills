/// <reference types="vite/client" />
import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { View, Text } from "react-native-web";
import {
  Layers3,
  MessageCircle,
  History,
  Inbox,
  ArrowUpRight,
  RefreshCw,
  ChevronRight,
  Check,
  GitPullRequest,
  Search,
  X,
  Clock3,
  Activity,
  Play,
  ArrowLeft,
  CheckCheck,
  PanelLeft,
  AlertCircle,
} from "lucide-react";
import {
  chat,
  cmuxWorkspaces,
  media,
  saveCmuxWorkspaces,
  work,
} from "./api";
import {
  active,
  cardKey,
  decisionPayload,
  requiresHumanDecision,
  type Job,
  type Card,
  type Snapshot,
  type Attachment,
} from "./model";
import type { CmuxWorkspace, CmuxWorkspaceSnapshot } from "./api";
import { DesktopAttentionRuntime, attentionDecisionKey } from "./attentionRuntime.ts";
import type { AttentionContext, AttentionSnapshot, AttentionUpdate, ChatAttentionContext } from "./attentionRuntime.ts";
import { attentionGeneration, nativeOpenMessage, nativePermissionEvent, sendNativeAttention } from "./nativeAttention.ts";
import Chat from "./Chat";
import { DecisionQueue, loadDecisionFixture } from "./DecisionQueue";
import "./style.css";

const nav = [
  { name: "Chat", icon: MessageCircle },
  { name: "Queue", icon: Inbox },
  { name: "Cards", icon: Layers3 },
  { name: "History", icon: History },
] as const;
type Page = (typeof nav)[number]["name"];
type Display = Card | Job | "create";
const title = (job: Job) =>
  job.kind === "check"
    ? "Run checks"
    : job.kind === "recovery"
      ? "Recovery exercise"
      : job.payload;
const when = (at: number) =>
  new Date(at * 1000).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });

const unavailableStatus = (reason: CmuxWorkspace["reason"]) =>
  reason === "timeout"
    ? "Status unavailable · cmux did not respond"
    : reason === "unsupported_response"
      ? "Status unavailable · cmux returned an unsupported status"
      : reason === "busy"
        ? "Status unavailable · too many cmux refreshes are running"
        : "Status unavailable · cmux is unreachable";

function CmuxWorkspaceSection({
  snapshot,
  onSave,
}: {
  snapshot: CmuxWorkspaceSnapshot;
  onSave: (items: Array<{ id: string; label: string }>, revision: number) => Promise<boolean>;
}) {
  const [managing, setManaging] = useState(false);
  const [workspaceId, setWorkspaceId] = useState("");
  const [label, setLabel] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [clockNow, setClockNow] = useState(Date.now());
  const settingsBlocked = snapshot.config_state === "error" ||
    snapshot.state === "config_error" || snapshot.state === "authorization_changed";
  const rows = snapshot.workspaces ?? [];
  const nextFreshExpiry = rows.reduce((earliest, row) => {
    if (row.status_state !== "fresh" || row.status_observed_at === null) return earliest;
    const expiresAt = (row.status_observed_at + 30) * 1000;
    return expiresAt > clockNow ? Math.min(earliest, expiresAt) : earliest;
  }, Number.POSITIVE_INFINITY);
  useEffect(() => {
    if (!Number.isFinite(nextFreshExpiry)) return;
    const timer = window.setTimeout(
      () => setClockNow(Date.now()),
      Math.max(0, nextFreshExpiry - Date.now() + 1),
    );
    return () => window.clearTimeout(timer);
  }, [nextFreshExpiry]);

  async function replace(items: Array<{ id: string; label: string }>) {
    if (settingsBlocked || snapshot.config_revision === null || saving) return false;
    setSaving(true);
    setSaveError("");
    try {
      const result = await saveCmuxWorkspaces(snapshot.config_revision, items);
      if (result.error === "configuration_changed") {
        setSaveError("Authorization changed elsewhere. Refresh cmux status before editing.");
        return false;
      }
      if (result.config_state !== "ready") throw new Error("Configuration could not be saved.");
      return await onSave(
        result.workspaces ?? items,
        result.config_revision ?? (snapshot.config_revision ?? 0) + 1,
      );
    } catch (error) {
      setSaveError((error as Error).message || "Configuration could not be saved.");
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function addWorkspace() {
    const id = workspaceId.trim().toLowerCase();
    const name = label.trim();
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id) || !name) {
      setSaveError("Enter a cmux workspace UUID and a label.");
      return;
    }
    if (rows.some((row) => row.id === id)) {
      setSaveError("That workspace is already authorized.");
      return;
    }
    if (rows.length >= 16) {
      setSaveError("Mairon can authorize up to 16 cmux workspaces.");
      return;
    }
    if (await replace([...rows.map(({ id, label }) => ({ id, label })), { id, label: name }])) {
      setWorkspaceId("");
      setLabel("");
    }
  }

  async function removeWorkspace(id: string) {
    await replace(rows.filter((row) => row.id !== id).map(({ id: rowId, label: name }) => ({ id: rowId, label: name })));
  }

  return (
    <section className="cmux-section" aria-labelledby="cmux-workspaces-heading">
      <div className="cmux-heading">
        <div>
          <h2 id="cmux-workspaces-heading">cmux workspaces</h2>
          <p className="muted">Workspace names are stored locally for work you explicitly authorize. Read-only activity only: branch, latest activity and whether it needs attention. No terminal text or commands. This is separate from supervisor jobs and human decisions.</p>
        </div>
        <button
          className="link"
          aria-label="Manage cmux workspace access"
          aria-expanded={managing}
          aria-controls="cmux-workspace-settings"
          disabled={settingsBlocked}
          onClick={() => { setManaging(!managing); setSaveError(""); }}
        >
          {managing ? "Done" : "Manage access"}
        </button>
      </div>

      {snapshot.state === "loading" && <p role="status">Loading cmux workspace status…</p>}
      {snapshot.state === "offline" && <p role="status" className="alert">cmux status could not be refreshed. Previously verified rows are marked stale.</p>}
      {snapshot.state === "authorization_changed" && <p role="status" className="alert">Workspace authorization changed during refresh. Refresh status before continuing.</p>}
      {(snapshot.config_state === "error" || snapshot.state === "config_error") && <p role="status" className="alert">Local cmux authorization settings could not be read. Reload Mairon before editing this list.</p>}
      {!settingsBlocked && (snapshot.state === "unconfigured" || (snapshot.state === "empty" && rows.length === 0)) && (
        <p className="empty">No cmux workspaces are authorized.</p>
      )}

      {rows.length > 0 && (
        <div className="cmux-workspace-list">
          {rows.map((row) => {
            const expired = row.status_state === "fresh" && row.status_observed_at !== null &&
              clockNow / 1000 - row.status_observed_at > 30;
            const stateText = row.status_state === "fresh" && !expired
              ? `CMUX status · ${row.status ?? "unavailable"}`
              : row.status_state === "stale" && row.status
                ? `Stale · last status ${row.status} · refresh failed`
                : expired && row.status
                  ? `Stale · last status ${row.status} · refresh required`
                  : unavailableStatus(row.reason);
            const checkedAt = row.status_observed_at === null
              ? ""
              : ` Last successful status check ${when(row.status_observed_at)}.`;
            return (
              <article className="cmux-workspace" key={row.id} aria-label={`CMUX workspace ${row.label}`}>
                <div className="cmux-workspace__main">
                  <strong>{row.label}</strong>
                  <small>{row.id}</small>
                  <span role="status" aria-label={`CMUX workspace ${row.label}. ${stateText}.${checkedAt}`}>
                    {stateText}
                  </span>
                  {row.status_state !== "unavailable" && (
                    <small>
                      Branch {row.branch ?? "unknown"} · Latest activity{" "}
                      {row.latest_activity_at ? when(row.latest_activity_at) : "unknown"}
                    </small>
                  )}
                  {row.status_observed_at !== null && (
                    <small>Last successful status check {when(row.status_observed_at)}</small>
                  )}
                </div>
                {managing && !settingsBlocked && (
                  <button className="link" aria-label={`Remove ${row.label}`} disabled={saving} onClick={() => void removeWorkspace(row.id)}>
                    Remove
                  </button>
                )}
              </article>
            );
          })}
        </div>
      )}

      {managing && !settingsBlocked && (
        <div id="cmux-workspace-settings" className="cmux-settings">
          <label>
            Workspace ID
            <input aria-label="cmux workspace ID" value={workspaceId} onChange={(event) => setWorkspaceId(event.currentTarget.value)} placeholder="cmux workspace UUID" autoComplete="off" />
          </label>
          <label>
            Display label
            <input aria-label="Workspace label" value={label} onChange={(event) => setLabel(event.currentTarget.value)} placeholder="Build workspace" maxLength={80} />
          </label>
          <button className="primary" disabled={saving} onClick={() => void addWorkspace()}>
            {saving ? "Saving…" : "Authorize workspace"}
          </button>
          {saveError && <p role="alert" className="alert">{saveError}</p>}
        </div>
      )}
    </section>
  );
}
function Preview({
  lane,
  id,
  item,
}: {
  lane: string;
  id: string;
  item: Attachment;
}) {
  const [url, set] = useState(""),
    [error, fail] = useState(false),
    [attempt, retry] = useState(0);
  useEffect(() => {
    let pending = true,
      href = "";
    fail(false);
    set("");
    media(lane, id, item.id)
      .then((blob) => {
        if (pending) {
          href = URL.createObjectURL(blob);
          set(href);
        }
      })
      .catch(() => {
        if (pending) fail(true);
      });
    return () => {
      pending = false;
      if (href) URL.revokeObjectURL(href);
    };
  }, [lane, id, item.id, attempt]);
  return (
    <figure>
      <figcaption>{item.label || item.kind}</figcaption>
      {error ? (
        <button onClick={() => retry(attempt + 1)}>
          Media unavailable · Retry
        </button>
      ) : !url ? (
        "Loading…"
      ) : item.kind === "video" ? (
        <video controls src={url} onError={() => fail(true)} />
      ) : (
        <img
          src={url}
          alt={item.label || "Review evidence"}
          onError={() => fail(true)}
        />
      )}
    </figure>
  );
}
const choices = [
  { label: "Portrait", src: "/portrait.png" },
  { label: "Ribbon", src: "/icons/ribbon.png" },
  { label: "Forged M", src: "/icons/forge.png" },
  { label: "Decision Stack", src: "/icons/stack.png" },
];
function App() {
  const [icon, setIcon] = useState(
    () =>
      choices.find(
        (item) => item.label === localStorage.getItem("mairon.icon"),
      ) ?? choices[0],
  );
  const [chooser, showChooser] = useState(false);
  useEffect(() => {
    const fav = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if (fav) fav.href = icon.src;
  }, [icon]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        showChooser(false);
        select(undefined);
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);

  const [page, go] = useState<Page>(nav[0].name),
    [selected, select] = useState<Display>(),
    [brief, catchUp] = useState(false);
  const attentionGenerationRef = useRef<string>("");
  if (!attentionGenerationRef.current) attentionGenerationRef.current = attentionGeneration();
  const attentionRuntimeRef = useRef<DesktopAttentionRuntime | null>(null);
  if (!attentionRuntimeRef.current) {
    attentionRuntimeRef.current = new DesktopAttentionRuntime({
      storage: localStorage,
      generation: attentionGenerationRef.current,
      scope: "",
      sendNative: sendNativeAttention,
    });
  }
  const [attentionSnapshot, setAttentionSnapshot] = useState<AttentionSnapshot>(
    () => attentionRuntimeRef.current!.snapshot(),
  );
  const [attentionContext, setAttentionContext] = useState<AttentionContext>({scope: "", available: false, routes: [], decisions: []});
  const attentionContextRef = useRef(attentionContext);
  const refreshedAttentionScopes = useRef(new Set<string>());
  const decisionKeys = useRef<string[]>([]);
  const [attentionRoute, setAttentionRoute] = useState("");
  const pendingAttentionOpen = useRef<{id: string; scope: string} | null>(null);
  const [data, set] = useState<Snapshot>({
      cards: [],
      history: [],
      errors: [],
    }),
    [jobs, list] = useState<Job[]>([]);
  const [cmuxSnapshot, setCmuxSnapshot] = useState<CmuxWorkspaceSnapshot>({
    config_state: "unconfigured",
    state: "loading",
    config_revision: 0,
    observed_at: 0,
    workspaces: [],
  });
  const [jobState, setJobState] = useState<"loading" | "ready" | "stale" | "offline">("loading");
  const hasJobSnapshot = useRef(false);
  const [cardState, setCardState] = useState<"loading" | "ready" | "partial" | "stale" | "offline">("loading");
  const [cardSnapshotScope, setCardSnapshotScope] = useState("");
  const hasCardSnapshot = useRef(false);
  const [sync, setSync] = useState(false),
    [err, warn] = useState(""),
    [query, filter] = useState(""),
    [host, choose] = useState("linux"),
    [kind, action] = useState("check"),
    [input, edit] = useState("");
  const [working, busy] = useState(false),
    [notice, report] = useState(""),
    [last, seen] = useState<Record<string, string>>(() =>
      JSON.parse(localStorage.getItem("mairon.read.byJob") || "{}"),
    );
  const clock = useRef(0),
    cmuxClock = useRef(0),
    [ok, online] = useState(false);
  const [pinned, pin] = useState<{
    id: string;
    kind: string;
    host: string;
    payload: string;
  } | null>(() =>
    JSON.parse(localStorage.getItem("mairon.pendingWork") || "null"),
  );
  function attentionContextFromChat(context: ChatAttentionContext) {
    const runtime = attentionRuntimeRef.current!;
    const previous = attentionContextRef.current;
    // An empty failed startup response cannot prove the previous pairing was revoked.
    // Keep its last confirmed count until an authoritative destination list arrives.
    const nextContext = !context.available && !context.scope && previous.scope
      ? {...context, scope: previous.scope, routes: []}
      : context;
    const scopeChanged = nextContext.scope !== previous.scope;
    const availabilityChanged = nextContext.available !== previous.available;
    if (scopeChanged) {
      decisionKeys.current = [];
      setCardSnapshotScope("");
      if (nextContext.scope) runtime.setScope(nextContext.scope, nextContext.routes);
      else runtime.clearBinding();
    }
    const next = {...nextContext, decisions: decisionKeys.current};
    attentionContextRef.current = next;
    setAttentionContext(next);
    setAttentionSnapshot(runtime.snapshot());
    if (scopeChanged || availabilityChanged) runtime.synchronize();
    if (next.scope && next.available && scopeChanged && !refreshedAttentionScopes.current.has(next.scope)) {
      refreshedAttentionScopes.current.add(next.scope);
      void refresh();
    }
    if (next.scope && next.available) queueMicrotask(drainPendingAttentionOpen);
  }
  function attentionRepliesFromChat(update: AttentionUpdate) {
    const context = attentionContextRef.current;
    const runtime = attentionRuntimeRef.current!;
    if (update.scope !== context.scope || !context.available) return;
    const replies = update.replies?.filter((reply) => context.routes.includes(reply.route));
    if (update.replies?.length && !replies?.length) return;
    setAttentionSnapshot(runtime.apply({...update, ...(replies ? {replies} : {})}));
  }
  function setAttentionPreference(change: Partial<AttentionSnapshot["preferences"]>) {
    setAttentionSnapshot(attentionRuntimeRef.current!.setPreferences(change));
  }
  async function refresh() {
    const t = ++clock.current;
    const attentionScopeAtStart = attentionContextRef.current.scope;
    const cmuxRequest = ++cmuxClock.current;
    setSync(true);
    const errors: string[] = [];
    await Promise.all([
      chat<Snapshot>({ op: "reviews" })
        .then((r) => {
          if (t === clock.current) {
            set(r);
            hasCardSnapshot.current = true;
            setCardSnapshotScope(attentionScopeAtStart);
            setCardState(r.errors.length ? "partial" : "ready");
            errors.push(...r.errors);
          }
        })
        .catch(() => {
          if (t !== clock.current) return;
          setCardState(hasCardSnapshot.current ? "stale" : "offline");
          errors.push("Reviews are unavailable.");
        }),
      work<{ jobs: Job[] }>({ op: "list" })
        .then((r) => {
          if (t !== clock.current) return;
          list([...r.jobs].sort((a, b) => b.updated_at - a.updated_at));
          hasJobSnapshot.current = true;
          setJobState("ready");
          const previous = JSON.parse(
            localStorage.getItem("mairon.pendingWork") || "null",
          );
          if (
            previous &&
            r.jobs.some(
              (j) =>
                j.id === previous.id &&
                j.kind === previous.kind &&
                j.payload === previous.payload &&
                (j.submitted_host || j.host) === previous.host,
            )
          ) {
            localStorage.removeItem("mairon.pendingWork");
            pin(null);
          }
        })
        .catch(() => {
          if (t !== clock.current) return;
          setJobState(hasJobSnapshot.current ? "stale" : "offline");
          errors.push("The work supervisor is offline.");
        }),
      cmuxWorkspaces(true)
        .then((snapshot) => {
          if (t === clock.current && cmuxRequest === cmuxClock.current) setCmuxSnapshot(snapshot);
        })
        .catch(() => {
          if (t !== clock.current || cmuxRequest !== cmuxClock.current) return;
          setCmuxSnapshot((previous) => ({
            ...previous,
            state: "offline",
            workspaces: previous.workspaces.map((row) => ({
              ...row,
              status_state: row.status === null ? "unavailable" : "stale",
              reason: "cmux_unavailable",
            })),
          }));
        }),
    ]);
    if (t === clock.current) {
      warn(errors.join(" "));
      setSync(false);
      online(!errors.length);
    }
  }
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => {
      if (!document.hidden) void refresh();
    }, 45000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    const scope = attentionContext.scope;
    if (!scope) return;
    const runtime = attentionRuntimeRef.current!;
    const authoritative = cardSnapshotScope === scope && cardState === "ready" && data.errors.length === 0;
    const decisions = authoritative
      ? data.cards.map((card) => ({
          workflow: card.workflow,
          repository: card.repository,
          number: card.number,
          head: card.head,
          actionable: requiresHumanDecision(card),
        }))
      : undefined;
    decisionKeys.current = authoritative
      ? decisions!.filter((decision) => decision.actionable).map(attentionDecisionKey)
      : [];
    setAttentionContext((current) => ({...current, decisions: decisionKeys.current}));
    setAttentionSnapshot(runtime.apply(authoritative
      ? {scope, decisionsSnapshot: decisions!}
      : {scope, stale: true}));
  }, [attentionContext.scope, cardSnapshotScope, cardState, data]);

  const pending = cardState === "ready" ? data.cards.filter(requiresHumanDecision) : [];
  const live = jobs.filter(active),
    queued = jobs.filter((j) => j.status === "queued"),
    past = jobs.filter((j) => !active(j) && j.status !== "queued");
  const version = (j: Job) =>
    [j.updated_at, j.status, j.evidence?.length ?? 0].join(":");
  const updates = jobs.filter((j) => version(j) !== last[j.id]);
  function open(d?: Display) {
    select(d);
    report("");
  }
  function navigate(p: Page) {
    go(p);
    open();
    filter("");
    catchUp(false);
  }
  function openAttention(id: string, scope: string) {
    const runtime = attentionRuntimeRef.current!;
    const context = attentionContextRef.current;
    if (!context.available) {
      pendingAttentionOpen.current = {id, scope};
      return;
    }
    pendingAttentionOpen.current = null;
    if (scope !== context.scope) {
      report("This Mairon alert belongs to a previous connection. Refresh to check again.");
      return;
    }
    const target = runtime.resolveNotification(id, {
      scope: context.scope,
      available: context.available,
      routes: context.available ? context.routes : [],
      decisions: decisionKeys.current,
    });
    if (!target) {
      report("This Mairon alert is no longer current. Refresh to check again.");
      return;
    }
    if (target.page === "Chat") {
      setAttentionRoute(target.route);
      navigate("Chat");
      return;
    }
    const card = data.cards.find((item) => attentionDecisionKey({
      workflow: item.workflow, repository: item.repository, number: item.number, head: item.head, actionable: true,
    }) === target.key && requiresHumanDecision(item));
    if (!card) {
      report("This Mairon decision is no longer current. Refresh to check again.");
      return;
    }
    go("Cards");
    open(card);
    catchUp(false);
  }
  function drainPendingAttentionOpen() {
    const pending = pendingAttentionOpen.current;
    if (pending && attentionContextRef.current.available) openAttention(pending.id, pending.scope);
  }
  useEffect(() => {
    const permission = (event: Event) => {
      const value = nativePermissionEvent(event, attentionGenerationRef.current, attentionRuntimeRef.current!.currentScope);
      if (value) setAttentionSnapshot(attentionRuntimeRef.current!.setPermission(value));
    };
    const open = (event: Event) => {
      const target = nativeOpenMessage(event, attentionGenerationRef.current);
      if (target) openAttention(target.id, target.scope);
    };
    window.addEventListener("mairon-native-permission", permission);
    window.addEventListener("mairon-native-open", open);
    attentionRuntimeRef.current!.synchronize();
    sendNativeAttention({version: 1, generation: attentionGenerationRef.current,
      scope: attentionRuntimeRef.current!.currentScope, type: "ready"});
    return () => {
      window.removeEventListener("mairon-native-permission", permission);
      window.removeEventListener("mairon-native-open", open);
    };
  }, [data, attentionContext, cardState]);
  async function submit() {
    const req = pinned || {
      id: crypto.randomUUID(),
      kind,
      host,
      payload: input.trim(),
    };
    if (!req.payload || working) return;
    localStorage.setItem("mairon.pendingWork", JSON.stringify(req));
    pin(req);
    busy(true);
    try {
      const { job } = await work<{ job: Job }>({ op: "submit", ...req });
      if (
        job?.id !== req.id ||
        job.payload !== req.payload ||
        job.kind !== req.kind
      )
        throw Error();
      localStorage.removeItem("mairon.pendingWork");
      pin(null);
      edit("");
      open(job);
      void refresh();
    } catch {
      report("Acceptance unconfirmed. Retry uses the same saved request ID.");
    } finally {
      busy(false);
    }
  }
  async function reloadCmuxAfterAuthorization(items: Array<{ id: string; label: string }>, revision: number) {
    const request = ++cmuxClock.current;
    const previousRows = new Map(cmuxSnapshot.workspaces.map((row) => [row.id, row]));
    const savedRows = items.map((item) => {
      const previous = previousRows.get(item.id);
      return previous ? { ...previous, label: item.label } : {
        ...item,
        status: null,
        status_state: "unavailable" as const,
        status_observed_at: null,
        reason: "cmux_unavailable" as const,
      };
    });
    setCmuxSnapshot((previous) => ({
      ...previous,
      config_state: "ready",
      state: "loading",
      config_revision: revision,
      workspaces: savedRows,
    }));
    try {
      const snapshot = await cmuxWorkspaces(true);
      if (request !== cmuxClock.current) return false;
      setCmuxSnapshot(snapshot);
      return snapshot.config_state === "ready" && snapshot.state !== "authorization_changed";
    } catch {
      if (request === cmuxClock.current) {
        setCmuxSnapshot((previous) => ({
          ...previous,
          state: "offline",
          workspaces: previous.workspaces.map((row) => ({
            ...row,
            status_state: row.status === null ? "unavailable" : "stale",
            reason: "cmux_unavailable",
          })),
        }));
      }
      return false;
    }
  }
  async function decide(card: Card, a: "approve" | "request changes") {
    busy(true);
    try {
      const result = await chat<{ ok: boolean; already_recorded?: boolean; decision?: string }>(decisionPayload(card, a));
      if (!result.ok) throw Error("Decision not confirmed.");
      if (result.already_recorded) {
        if (result.decision !== "approve" && result.decision !== "request changes") {
          throw Error("Check History for the recorded decision.");
        }
        const outcome = result.decision === "approve" ? "Approved" : "Changes requested";
        report(outcome + " previously for " + card.head.slice(0, 12) + ". No new decision was recorded.");
      } else {
        report("Recorded for " + card.head.slice(0, 12));
      }
      void refresh();
    } catch (e) {
      report((e as Error).message);
    } finally {
      busy(false);
    }
  }
  const JobRow = ({ job }: { job: Job }) => (
    <button className="row" onClick={() => open(job)}>
      <i className="chip">
        <Activity size={19} />
      </i>
      <span className="grow">
        <strong>{title(job)}</strong>
        <small>
          {job.host} · {when(job.updated_at)}
        </small>
      </span>
      <span className="badge">{job.status}</span>
      <ChevronRight size={15} />
    </button>
  );
  function cardRow(c: Card) {
    return (
      <button key={cardKey(c)} className="row" onClick={() => open(c)}>
        <i className="chip gold">
          <GitPullRequest size={18} />
        </i>
        <span className="grow">
          <strong>{c.title}</strong>
          <small>
            {c.repository} · #{c.number}
          </small>
        </span>
        <span className="badge sand">
          {c.decision || (c.needsDecision ? "Decision requested" : c.decisions ? "Available in Cards" : "Read only")}
        </span>
        <ChevronRight size={15} />
      </button>
    );
  }
  const category = (items: Job[]) =>
    items.map((j) => <JobRow key={j.id} job={j} />);
  const matches = (text: string) =>
    text.toLowerCase().includes(query.toLowerCase());
  const detail =
    selected === "create" ? (
      <>
        <h2>Start a tracked task</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <label>
            Worker
            <select
              disabled={!!pinned}
              value={pinned?.host || host}
              onChange={(e) => choose(e.target.value)}
            >
              <option value="linux">Linux</option>
              <option value="mac">Mac</option>
            </select>
          </label>
          <label>
            Action
            <select
              disabled={!!pinned}
              value={pinned?.kind || kind}
              onChange={(e) => action(e.target.value)}
            >
              <option value="check">Run checks</option>
              <option value="recovery">Recovery</option>
              <option value="agent">Agent analysis</option>
            </select>
          </label>
          <label>
            Work description
            <textarea
              disabled={!!pinned}
              value={pinned?.payload || input}
              onChange={(e) => edit(e.target.value)}
              rows={4}
              required
            />
          </label>
          <button disabled={working} className="primary">
            <Play size={15} />
            {pinned ? "Retry saved task" : "Start task"}
          </button>
        </form>
      </>
    ) : selected && "head" in selected ? (
      <>
        <p className="kicker">
          {selected.repository} / #{selected.number}
        </p>
        <h2>{selected.title}</h2>
        <code>{selected.head}</code>
        <p>{selected.workflow}</p>
        {selected.url ===
          "https://github.com/" +
            selected.repository +
            "/pull/" +
            selected.number && (
          <a href={selected.url} target="_blank" rel="noreferrer">
            Open pull request <ArrowUpRight size={14} />
          </a>
        )}
        <h3>Evidence</h3>
        {selected.evidence.map((s, i) => (
          <p key={i} className="evidence">
            {s}
          </p>
        ))}
        {selected.media?.map((group) => (
          <div className="mediaPair" key={group.lane + group.turnID}>
            {group.attachments.map((item) => (
              <Preview
                key={item.id}
                item={item}
                lane={group.lane}
                id={group.turnID}
              />
            ))}
          </div>
        ))}
        {pending.some((c) => c.repository === selected.repository && c.number === selected.number && c.head === selected.head && c.workflow === selected.workflow) && (
          <>
            <h3>Requested decision</h3>
            <p>
              Recorded on this Mac for the displayed commit. No GitHub vote or
              merge.
            </p>
            <div className="bar">
              <button
                className="primary"
                disabled={working}
                onClick={() => decide(selected, "approve")}
              >
                <Check size={16} /> Approve
              </button>
              <button
                className="neutral"
                disabled={working}
                onClick={() => decide(selected, "request changes")}
              >
                Request changes
              </button>
            </div>
          </>
        )}
      </>
    ) : selected ? (
      <>
        <p className="kicker">
          {selected.host} / {selected.kind}
        </p>
        <h2>{title(selected)}</h2>
        <p>{selected.payload}</p>
        <code>{selected.id}</code>
        <h3>{selected.status}</h3>
        {selected.instinct_note && <p>{selected.instinct_note}</p>}
        {selected.evidence?.map((s, i) => (
          <pre key={i}>{JSON.stringify(s, null, 2)}</pre>
        ))}
        {(active(selected) || selected.status === "queued") && (
          <button
            className="neutral"
            onClick={async () => {
              try {
                await work({ op: "stop", id: selected.id });
                report("Stop requested.");
                void refresh();
              } catch {
                report("Stop unconfirmed.");
              }
            }}
          >
            Request stop
          </button>
        )}
      </>
    ) : null;
  return (
    <div className="shell">
      <aside className="rail">
        <button
          className="brand"
          aria-label="Preview workspace icons"
          onClick={() => showChooser(true)}
        >
          <img alt="" src={icon.src} />
          <b>Mairon</b>
        </button>
        {chooser && (
          <div className="shade" onClick={() => showChooser(false)}>
            <section
              className="drawer"
              role="dialog"
              aria-label="Workspace icon"
              onClick={(e) => e.stopPropagation()}
            >
              <button
                className="round"
                aria-label="Close"
                onClick={() => showChooser(false)}
              >
                <X size={18} />
              </button>
              <h2>Workspace icon</h2>
              <p>
                Preview a mark for this workspace. The home screen icon stays
                unchanged.
              </p>
              <div className="iconGrid">
                {choices.map((item) => (
                  <button
                    className={item === icon ? "selected" : ""}
                    key={item.label}
                    onClick={() => {
                      setIcon(item);
                      localStorage.setItem("mairon.icon", item.label);
                    }}
                  >
                    <img src={item.src} alt="" />
                    {item.label}
                  </button>
                ))}
              </div>
            </section>
          </div>
        )}
        <div className="railtitle">Workspace</div>
        <nav>
          {nav.map(({ name, icon: Icon }) => (
            <button
              key={name}
              aria-label={name}
              aria-current={page === name ? "page" : undefined}
              onClick={() => navigate(name)}
              style={{
                borderRadius: 12,
                backgroundColor: page === name ? "#dcece6" : "transparent",
              }}
            >
              <div className={"navitem " + (page === name ? "chosen" : "")}>
                <Icon size={19} />
                <span>{name}</span>
                {name === "Cards" && pending.length > 0 && (
                  <em>{pending.length}</em>
                )}
                {name === "Chat" && attentionSnapshot.badge > 0 && (
                  <em aria-label={`${attentionSnapshot.badge} unread replies and decisions`}>
                    {attentionSnapshot.badge === 99 ? "99+" : attentionSnapshot.badge}
                  </em>
                )}
              </div>
            </button>
          ))}
        </nav>
        <details className="attention-settings">
          <summary>Attention settings</summary>
          <label>
            <input type="checkbox" checked={attentionSnapshot.preferences.dockBadge}
              onChange={(event) => setAttentionPreference({dockBadge: event.currentTarget.checked})} />
            Show Dock badge
          </label>
          <label>
            <input type="checkbox" checked={attentionSnapshot.preferences.replyAlerts}
              onChange={(event) => setAttentionPreference({replyAlerts: event.currentTarget.checked})} />
            Reply alerts
          </label>
          <label>
            <input type="checkbox" checked={attentionSnapshot.preferences.decisionAlerts}
              onChange={(event) => setAttentionPreference({decisionAlerts: event.currentTarget.checked})} />
            Decision alerts
          </label>
          <label>
            <input type="checkbox" checked={attentionSnapshot.preferences.systemAlerts}
              onChange={(event) => setAttentionPreference({systemAlerts: event.currentTarget.checked})} />
            macOS alerts
          </label>
          <small>System alerts are optional. The in-app count remains available if macOS permission is denied.</small>
          {attentionSnapshot.permission === "denied" && (
            <button type="button" onClick={() => attentionRuntimeRef.current!.openSystemSettings()}>
              Open macOS notification settings
            </button>
          )}
          {attentionSnapshot.permission === "authorized" && attentionSnapshot.preferences.systemAlerts && (
            <button type="button" onClick={() => attentionRuntimeRef.current!.testNotification()}>
              Send test alert
            </button>
          )}
        </details>
        <div className="railfoot">
          <span className={"dot " + (ok ? "online" : "")} />
          {sync ? "Updating…" : ok ? "Connected" : "Check connection"}
        </div>
      </aside>
      <main className="workspace">
        <div className="chatMount" hidden={page !== "Chat"}>
          <Chat icon={icon.src} active={page === "Chat"} attentionRoute={attentionRoute}
            onAttentionContext={attentionContextFromChat} onAttentionReplies={attentionRepliesFromChat}
            onAttentionRouteConsumed={() => setAttentionRoute("")} />
        </div>
        {page !== "Chat" && (
          <div className="scroll">
            <div className="content">
              <div className="topbar">
                <span className="crumb">
                  <PanelLeft size={16} /> Workspace <ChevronRight size={13} />{" "}
                  {page}
                </span>
                <button
                  className="round"
                  aria-label="Refresh"
                  onClick={() => refresh()}
                  disabled={sync}
                >
                  <RefreshCw size={17} />
                </button>
              </div>
              <div className="bar heading">
                <h1>{brief ? "Catch up" : page}</h1>
                {page === "Queue" && !brief && (
                  <button className="primary" onClick={() => open("create")}>New task</button>
                )}
                {brief && (
                  <button className="neutral" onClick={() => catchUp(false)}>
                    <ArrowLeft size={15} />
                    Queue
                  </button>
                )}
              </div>
              {err && (
                <p className="alert">
                  <AlertCircle size={16} /> {err}
                </p>
              )}
              {page === "Queue" && !brief && (
                <>
                  <p className="muted" role="status">Supervisor-tracked jobs only. Chat conversations and work outside this supervisor are not counted here.</p>
                  <View
                    style={{ flexDirection: "row", gap: 12, marginBottom: 24 }}
                  >
                    {[
                      [live.length, "Running"],
                      [pending.length, "Decisions"],
                      [queued.length, "Queued"],
                    ].map(([n, t], i) => (
                      <View
                        key={t}
                        style={{
                          flex: 1,
                          borderRadius: 17,
                          borderWidth: 1,
                          borderColor: i === 1 ? "#c5ded4" : "#e4e7e2",
                          backgroundColor: i === 1 ? "#e8f5ef" : "white",
                          padding: 18,
                        }}
                      >
                        <div className="stat">
                          {i === 0 ? (
                            <Activity size={18} />
                          ) : i === 1 ? (
                            <CheckCheck size={19} />
                          ) : (
                            <Clock3 size={17} />
                          )}{" "}
                          {t}
                        </div>
                        <Text
                          style={{
                            fontSize: 32,
                            letterSpacing: -1,
                            fontWeight: "600",
                            marginTop: 10,
                            color: "#132e2b",
                          }}
                        >
                          {i === 1
                            ? cardState === "ready" ? n : cardState === "loading" ? "…" : "?"
                            : jobState !== "ready" && !hasJobSnapshot.current ? jobState === "loading" ? "…" : "?" : jobState === "stale" ? `${n}*` : n}
                        </Text>
                      </View>
                    ))}
                  </View>
                  <CmuxWorkspaceSection
                    snapshot={cmuxSnapshot}
                    onSave={reloadCmuxAfterAuthorization}
                  />
                  <button className="catchup" onClick={() => catchUp(true)}>
                    <Clock3 size={17} />
                    <b>Catch up</b>
                    <span>{updates.length} work updates</span>
                    <ChevronRight size={16} />
                  </button>
                  <h2>Running now</h2>
                  {jobState === "stale" && <p className="alert" role="status">Showing the last verified supervisor snapshot. It may be out of date.</p>}
                  {jobState === "offline" && <p className="alert" role="status">Supervisor status is unavailable. No empty state can be verified yet.</p>}
                  <div className="rows">
                    {live.length ? (
                      category(live)
                    ) : (
                      <p className="empty">
                        {jobState === "loading" ? "Loading supervisor-tracked jobs…" : jobState === "ready" ? "Supervisor confirms no tracked jobs are running." : jobState === "stale" ? "No running jobs in the last verified snapshot." : "Running jobs could not be checked."}
                      </p>
                    )}
                  </div>
                  {jobState === "ready" && queued.length > 0 && (
                    <>
                      <h2>Up next</h2>
                      <div className="rows">{category(queued)}</div>
                    </>
                  )}
                  <div className="bar">
                    <h2>Explicit decisions requested</h2>
                    <button className="link" onClick={() => navigate("Cards")}>
                      View all <ChevronRight size={14} />
                    </button>
                  </div>
                  <div className="rows">
                    {pending.length ? (
                      pending.slice(0, 6).map(cardRow)
                    ) : (
                      <p className="empty">{cardState === "loading" ? "Loading explicit decision requests…" : cardState === "offline" ? "Decision requests are unavailable." : cardState === "stale" ? "Current decisions could not be verified. Refresh to check again." : cardState === "partial" ? "Some repositories could not be checked for explicit human decisions." : "No explicit human decisions are waiting on the current pull request revisions."}</p>
                    )}
                  </div>
                </>
              )}
              {brief && (
                <>
                  <div className="bar">
                    <h2>Work updates</h2>
                    {updates.length > 0 && (
                      <button
                        className="link"
                        onClick={() => {
                          const acknowledged = Object.fromEntries(
                            jobs.map((j) => [j.id, version(j)]),
                          );
                          localStorage.setItem(
                            "mairon.read.byJob",
                            JSON.stringify(acknowledged),
                          );
                          seen(acknowledged);
                        }}
                      >
                        Mark as read
                      </button>
                    )}
                  </div>
                  <div className="rows">
                    {updates.length ? (
                      category(updates)
                    ) : (
                      <p className="empty">You’re caught up.</p>
                    )}
                  </div>
                  <h2>Explicit human decisions</h2>
                  <div className="rows">{pending.map(cardRow)}</div>
                </>
              )}
              {page === "Cards" && (
                <>
                  {import.meta.env.DEV && new URLSearchParams(location.search).get("decision-queue-fixture") === "1" && (
                    <DecisionQueue load={loadDecisionFixture} />
                  )}
                  <label className="search">
                    <Search size={17} />
                    <input
                      placeholder="Search cards and work"
                      value={query}
                      onChange={(e) => filter(e.target.value)}
                    />
                  </label>
                  <h2>All pull requests</h2>
                  <div className="rows">
                    {data.cards
                      .filter((c) =>
                        matches(c.title + " " + c.repository + " #" + c.number),
                      )
                      .map(cardRow)}
                  </div>
                  <h2>Work</h2>
                  <div className="rows">
                    {category(
                      jobs.filter((j) =>
                        matches(j.payload + " " + j.kind + " " + j.host),
                      ),
                    )}
                  </div>
                </>
              )}
              {page === "History" && (
                <>
                  <h2>Decisions</h2>
                  <div className="rows">
                    {data.history.length ? (
                      data.history.map((r, i) => (
                        <div className="row" key={i}>
                          <Check size={17} />
                          <span className="grow">
                            {r.repository} #{r.number} · {r.action}
                            <small>
                              {r.head} · {when(r.at)}
                            </small>
                          </span>
                        </div>
                      ))
                    ) : (
                      <p className="empty">No decisions recorded yet</p>
                    )}
                  </div>
                  <h2>Past work</h2>
                  <div className="rows">{category(past)}</div>
                </>
              )}
            </div>
          </div>
        )}
      </main>
      {selected && (
        <div className="shade" onClick={() => open()}>
          <section
            className="drawer"
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
          >
            <button aria-label="Close" className="round" onClick={() => open()}>
              <X size={18} />
            </button>
            {detail}
            {notice && (
              <p role="status" className="alert">
                {notice}
              </p>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
