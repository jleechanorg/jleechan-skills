import type { AttentionPermission, NativeAttentionEvent } from "./attentionRuntime.ts";

type NativeMessageHandler = {postMessage: (message: NativeAttentionEvent) => void};
type NativeWindow = Window & {
  __MAIRON_ATTENTION_GENERATION__?: unknown;
  webkit?: {messageHandlers?: {maironAttention?: NativeMessageHandler}};
};

const generationPattern = /^[0-9a-f-]{36}$/i;

export function attentionGeneration(): string {
  const value = (window as NativeWindow).__MAIRON_ATTENTION_GENERATION__;
  return typeof value === "string" && generationPattern.test(value) ? value : crypto.randomUUID();
}

export function sendNativeAttention(event: NativeAttentionEvent): void {
  try { (window as NativeWindow).webkit?.messageHandlers?.maironAttention?.postMessage(event); }
  catch { /* Browser preview has no native bridge. */ }
}

export function nativePermissionEvent(event: Event, generation: string, scope: string): AttentionPermission | null {
  const detail = (event as CustomEvent<{generation?: unknown; scope?: unknown; permission?: unknown}>).detail;
  if (detail?.generation !== generation || detail.scope !== scope) return null;
  const permission = detail.permission;
  return permission === "authorized" || permission === "denied" || permission === "notDetermined"
    ? permission : null;
}

export function nativeOpenID(event: Event, generation: string): string | null {
  return nativeOpenMessage(event, generation)?.id ?? null;
}

export function nativeOpenMessage(event: Event, generation: string): {id: string; scope: string} | null {
  const detail = (event as CustomEvent<{generation?: unknown; id?: unknown; scope?: unknown}>).detail;
  if (detail?.generation !== generation) return null;
  const id = detail.id;
  const scope = detail.scope;
  return typeof id === "string" && generationPattern.test(id) && typeof scope === "string" &&
    scope.length <= 4096 ? {id, scope} : null;
}
