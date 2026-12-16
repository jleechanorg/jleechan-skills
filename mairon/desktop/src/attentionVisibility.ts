export type AttentionRect = {left: number; right: number; top: number; bottom: number};
export type AttentionReceiptShape = {id: string; state: string; replyId?: string; reply?: unknown};

export function attentionReceiptSignature(turns: readonly AttentionReceiptShape[]): string {
  return turns.map((turn) => [turn.id, turn.state, turn.replyId ?? "", Boolean(turn.reply)].join(":")).join("|");
}

function area(rect: AttentionRect): number {
  return Math.max(0, rect.right - rect.left) * Math.max(0, rect.bottom - rect.top);
}

export function isSufficientlyVisible(
  item: AttentionRect,
  container: AttentionRect,
  viewport: AttentionRect,
): boolean {
  const clip = {
    left: Math.max(container.left, viewport.left),
    right: Math.min(container.right, viewport.right),
    top: Math.max(container.top, viewport.top),
    bottom: Math.min(container.bottom, viewport.bottom),
  };
  const visible = {
    left: Math.max(item.left, clip.left),
    right: Math.min(item.right, clip.right),
    top: Math.max(item.top, clip.top),
    bottom: Math.min(item.bottom, clip.bottom),
  };
  const visibleArea = area(visible);
  const comparisonArea = Math.min(area(item), area(clip));
  return comparisonArea > 0 && visibleArea >= comparisonArea * 0.5;
}
