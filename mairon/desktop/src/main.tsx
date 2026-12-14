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
import { chat, media, work } from "./api";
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
import Chat from "./Chat";
import "./style.css";

const nav = [
  { name: "Queue", icon: Inbox },
  { name: "Chat", icon: MessageCircle },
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
  { label: "Ribbon", src: "/icons/ribbon.png" },
  { label: "Forged M", src: "/icons/forge.png" },
  { label: "Decision Stack", src: "/icons/stack.png" },
  { label: "Portrait", src: "/portrait.png" },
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

  const [page, go] = useState<Page>("Queue"),
    [selected, select] = useState<Display>(),
    [brief, catchUp] = useState(false);
  const [data, set] = useState<Snapshot>({
      cards: [],
      history: [],
      errors: [],
    }),
    [jobs, list] = useState<Job[]>([]);
  const [jobState, setJobState] = useState<"loading" | "ready" | "stale" | "offline">("loading");
  const hasJobSnapshot = useRef(false);
  const [cardState, setCardState] = useState<"loading" | "ready" | "partial" | "stale" | "offline">("loading");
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
    [ok, online] = useState(false);
  const [pinned, pin] = useState<{
    id: string;
    kind: string;
    host: string;
    payload: string;
  } | null>(() =>
    JSON.parse(localStorage.getItem("mairon.pendingWork") || "null"),
  );
  async function refresh() {
    const t = ++clock.current;
    setSync(true);
    const errors: string[] = [];
    await Promise.all([
      chat<Snapshot>({ op: "reviews" })
        .then((r) => {
          if (t === clock.current) {
            set(r);
            hasCardSnapshot.current = true;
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
              </div>
            </button>
          ))}
        </nav>
        <div className="railfoot">
          <span className={"dot " + (ok ? "online" : "")} />
          {sync ? "Updating…" : ok ? "Connected" : "Check connection"}
        </div>
      </aside>
      <main className="workspace">
        <div className="chatMount" hidden={page !== "Chat"}>
          <Chat icon={icon.src} />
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
