import { useEffect, useState } from "react";
import { chat } from "./api";
import { parsePairedAssistantDirectory, type AssistantDirectoryRow } from "./assistantDirectory";
import "./assistantDirectory.css";

function workLabel(work: AssistantDirectoryRow["work"]): string {
  switch (work.state) {
    case "working": return work.title;
    case "idle": return "Idle";
    case "stale": return "Stale";
    case "unknown": return "Unknown";
  }
}

export default function AssistantDirectory({ rows, state, openRoom, refresh }: {
  readonly rows: readonly AssistantDirectoryRow[];
  readonly state: "loading" | "ready" | "unavailable";
  /** The paired client revalidates the room binding before navigating. */
  readonly openRoom?: (assistantId: string) => void;
  readonly refresh?: () => void;
}) {
  return <section className="assistant-directory" aria-labelledby="assistant-directory-title">
    <header>
      <h2 id="assistant-directory-title">Assistants</h2>
      <p>Registration and last verified work. A configured route is not a verified room.</p>
      {refresh && <button type="button" className="neutral" onClick={refresh} disabled={state === "loading"}>Refresh assistants</button>}
    </header>
    {state !== "ready" ? <p role="status">{state === "loading" ? "Loading assistants…" : "Assistant status could not be verified."}</p>
      : rows.length === 0 ? <p role="status">No assistants configured.</p>
      : <ul className="assistant-directory__roster">
        {rows.map(row => <li key={row.id} className="assistant-directory__row">
          <h3>{row.name}</h3>
          <dl>
            <div><dt>Registration</dt><dd>{row.registration === "registered" ? "Registered" : "Not registered"}</dd></div>
            <div><dt>Current task</dt><dd>{workLabel(row.work)}</dd></div>
            <div><dt>Last verified</dt><dd>{row.lastVerifiedAt === null ? "Unknown" : (
              <time dateTime={new Date(row.lastVerifiedAt).toISOString()}>{new Date(row.lastVerifiedAt).toLocaleString()}</time>
            )}</dd></div>
          </dl>
          {openRoom && row.room && row.registration === "registered" && <button type="button" onClick={() => openRoom(row.id)}
            aria-label={`Open room for ${row.name}`}>Open room</button>}
        </li>)}
      </ul>}
  </section>;
}


export function PairedAssistantDirectory() {
  const [generation, setGeneration] = useState(0);
  const [snapshot, setSnapshot] = useState<{ generation: number; state: "ready" | "unavailable"; rows: AssistantDirectoryRow[] }>();
  useEffect(() => {
    const client = new AbortController();
    const signal = client.signal;
    void chat<unknown>({ op: "assistant_directory" }, signal).then(parsePairedAssistantDirectory).then(rows => {
      if (!signal.aborted) setSnapshot({ generation, state: "ready", rows });
    }).catch(() => {
      if (!signal.aborted) setSnapshot({ generation, state: "unavailable", rows: [] });
    });
    return () => client.abort();
  }, [generation]);
  const current = snapshot?.generation === generation ? snapshot : undefined;
  return <AssistantDirectory rows={current?.rows ?? []} state={current?.state ?? "loading"} refresh={() => setGeneration(n => n + 1)} />;
}
