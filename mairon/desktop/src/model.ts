export type Job = {
  id: string;
  host: string;
  submitted_host?: string;
  kind: string;
  status: string;
  payload: string;
  updated_at: number;
  evidence?: unknown[];
  instinct_note?: string;
};
export type Attachment = {
  kind: "image" | "video";
  label?: string;
  id: string;
};
export type Card = {
  repository: string;
  title: string;
  head: string;
  url: string;
  number: number;
  decisions: boolean;
  needsDecision?: boolean;
  decision?: string;
  workflow: string;
  evidence: string[];
  media?: { lane: string; turnID: string; attachments: Attachment[] }[];
};
export type Decision = Pick<Card, "repository" | "number" | "head"> & {
  action: string;
  at: number;
};
export type Snapshot = { cards: Card[]; history: Decision[]; errors: string[] };
export const cardKey = (c: Pick<Card, "repository" | "number" | "head">) =>
  c.repository + "#" + c.number + "@" + c.head;
export const requiresHumanDecision = (c: Card) =>
  c.needsDecision === true && c.decisions && !c.decision;
export const active = (j: Job) =>
  ["running", "claimed", "stop_requested"].includes(j.status);
export const decisionPayload = (
  c: Card,
  action: "approve" | "request changes",
) => {
  if (!c.decisions || !/^[a-f0-9]{40}([a-f0-9]{24})?$/i.test(c.head))
    throw new Error("A current full revision is required.");
  return {
    op: "decide",
    workflow: c.workflow,
    repository: c.repository,
    number: c.number,
    head: c.head,
    action,
  };
};
