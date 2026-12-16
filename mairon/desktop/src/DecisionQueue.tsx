import { useEffect, useState } from "react";

export type DecisionCard = {
  id: string;
  revision: number;
  state: "open" | "answered" | "expired" | "withdrawn" | "superseded";
  source: string;
  work_id?: string | null;
  deadline?: number | null;
  entry: {
    summary: string;
    question: string;
    no_response: string;
    options: { id: string; label: string; consequence: string }[];
    recommendation?: string;
  };
};

export type DecisionSnapshot = { decisions: DecisionCard[]; as_of: number };

export function DecisionQueue({ load }: { load: () => Promise<DecisionSnapshot> }) {
  const [snapshot, setSnapshot] = useState<DecisionSnapshot>();
  const [status, setStatus] = useState<"loading" | "ready" | "offline">("loading");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let active = true;
    load().then(
      (value) => { if (active) { setSnapshot(value); setStatus("ready"); } },
      () => { if (active) setStatus("offline"); },
    );
    return () => { active = false; };
  }, [load, refresh]);
  const open = (snapshot?.decisions ?? []).filter((item) => item.state === "open");
  return (
    <section aria-labelledby="decision-queue-heading">
      <h2 id="decision-queue-heading">Needs decision</h2>
      <button onClick={() => setRefresh((previous) => previous + 1)}>Refresh decisions</button>
      <p role="status">
        {status === "loading" ? "Checking decisions…" : status === "offline"
          ? snapshot ? "Showing the last snapshot. Current decisions are unavailable." : "Decisions are unavailable."
          : `Checked ${new Date((snapshot?.as_of ?? 0) * 1000).toLocaleString()}`}
      </p>
      {status === "ready" && open.length === 0 && <p>No decisions need attention.</p>}
      {open.map((card) => (
        <article key={card.id} className="row">
          <div className="grow">
            <h3>{card.entry.summary}</h3>
            <p>{card.entry.question}</p>
            <small>{card.source}{card.deadline ? ` · Due ${new Date(card.deadline * 1000).toLocaleString()}` : ""}</small>
            <ul>{card.entry.options.map((option) => (
              <li key={option.id}>{option.label}: {option.consequence}{option.id === card.entry.recommendation ? " (recommended)" : ""}</li>
            ))}</ul>
            <p>If unanswered: {card.entry.no_response}</p>
          </div>
        </article>
      ))}
    </section>
  );
}

// Explicit development fixture. No deployed browser route is registered here.
export const loadDecisionFixture = async (): Promise<DecisionSnapshot> => ({
  as_of: Math.floor(Date.now() / 1000),
  decisions: [{ id: "fixture", revision: 1, state: "open", source: "Example assistant",
    entry: { summary: "Confirm fallback checkout", question: "Use the spare checkout or wait?",
      no_response: "Wait without changing files.", options: [
        { id: "wait", label: "Wait", consequence: "No files change" },
        { id: "fallback", label: "Use the spare checkout", consequence: "Check the isolated checkout" },
      ], recommendation: "wait" } }],
});
