type Request = { op?: string; id?: string; lane?: string };
export type CmuxWorkspace = {
  id: string;
  label: string;
  status: string | null;
  attention?: "needs_attention" | "clear";
  branch?: string | null;
  latest_activity_at?: number | null;
  status_state: "fresh" | "stale" | "unavailable";
  status_observed_at: number | null;
  reason: "cmux_unavailable" | "timeout" | "unsupported_response" | "busy" | null;
};
export type CmuxWorkspaceSnapshot = {
  config_state: "unconfigured" | "ready" | "error";
  state: "loading" | "unconfigured" | "empty" | "ready" | "partial" | "config_error" | "authorization_changed" | "offline";
  config_revision: number | null;
  observed_at: number;
  workspaces: CmuxWorkspace[];
};

async function localJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init,
    cache: "no-store",
    credentials: "omit",
    redirect: "error",
    signal: AbortSignal.timeout(45000),
    headers: {
      "Content-Type": "application/json",
      "X-Mairon-Client": "desktop",
      ...init.headers,
    },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok && response.status !== 409) {
    throw new Error("Local workspace request failed (" + response.status + ").");
  }
  return body as T;
}

export function cmuxWorkspaces(refresh = true): Promise<CmuxWorkspaceSnapshot> {
  return localJson<CmuxWorkspaceSnapshot>(
    "/v1/cmux" + (refresh ? "?refresh=1" : ""),
  );
}

export function saveCmuxWorkspaces(
  expectedRevision: number,
  workspaces: Array<{ id: string; label: string }>,
): Promise<{
  config_state?: string;
  config_revision?: number;
  workspaces?: Array<{ id: string; label: string }>;
  error?: string;
}> {
  return localJson("/v1/cmux", {
    method: "POST",
    body: JSON.stringify({ op: "authorize", expected_revision: expectedRevision, workspaces }),
  });
}

async function post(path: string, body: object): Promise<Response> {
  const response = await fetch(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Mairon-Client": "desktop",
    },
    body: JSON.stringify(body),
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(45000),
  });
  if (response.ok) return response;
  const info = await response.json().catch(() => ({}));
  const req = body as Request;
  const notSent =
    response.status === 503 &&
    req.op === "send" &&
    info.not_sent === true &&
    !!req.id &&
    !!req.lane &&
    info.id === req.id &&
    info.lane === req.lane;
  const message =
    response.status === 409
      ? "The revision changed. Refresh to review the latest commit."
      : response.status === 422
        ? "Attachments unavailable for this destination."
        : notSent
          ? "Offline · not sent"
          : "Could not confirm the response (" + response.status + ").";
  throw Object.assign(new Error(message), { status: response.status, notSent });
}
export async function chat<T>(body: object): Promise<T> {
  return (await post("/v1/chat", body)).json();
}
export async function work<T>(body: object): Promise<T> {
  return (await post("/v1/work", body)).json();
}
export async function media(
  lane: string,
  id: string,
  attachment: string,
): Promise<Blob> {
  return (await post("/v1/chat", { op: "media", lane, id, attachment })).blob();
}
