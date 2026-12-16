export type AttentionRect = {left: number; right: number; top: number; bottom: number};
export type AttentionReceiptShape = {id: string; state: string; replyId?: string; reply?: unknown};

export function attentionReceiptSignature(turns: readonly AttentionReceiptShape[]): string {
  return turns.map((turn) => [turn.id, turn.state, turn.replyId ?? "", Boolean(turn.reply)].join(":")).join("|");
}

function area(rect: AttentionRect): number {
  return Math.max(0, rect.right - rect.left) * Math.max(0, rect.bottom - rect.top);
}

function clippedContainer(container: AttentionRect, viewport: AttentionRect): AttentionRect {
  return {
    left: Math.max(container.left, viewport.left),
    right: Math.min(container.right, viewport.right),
    top: Math.max(container.top, viewport.top),
    bottom: Math.min(container.bottom, viewport.bottom),
  };
}

export function minimumReadIntersectionRatio(
  item: AttentionRect,
  container: AttentionRect,
  viewport: AttentionRect,
): number {
  const clip = clippedContainer(container, viewport);
  const itemWidth = Math.max(0, item.right - item.left);
  const itemHeight = Math.max(0, item.bottom - item.top);
  const clipWidth = Math.max(0, clip.right - clip.left);
  const clipHeight = Math.max(0, clip.bottom - clip.top);
  if (!itemWidth || !itemHeight || !clipWidth || !clipHeight) return 1;
  const requiredArea = 0.5 * Math.min(itemWidth, clipWidth) * Math.min(itemHeight, clipHeight);
  return requiredArea / (itemWidth * itemHeight);
}

export function isSufficientlyVisible(
  item: AttentionRect,
  container: AttentionRect,
  viewport: AttentionRect,
): boolean {
  const clip = clippedContainer(container, viewport);
  const visible = {
    left: Math.max(item.left, clip.left),
    right: Math.min(item.right, clip.right),
    top: Math.max(item.top, clip.top),
    bottom: Math.min(item.bottom, clip.bottom),
  };
  return area(visible) >= area(item) * minimumReadIntersectionRatio(item, container, viewport);
}

export function readIntersectionThresholds(
  items: readonly AttentionRect[],
  container: AttentionRect,
  viewport: AttentionRect,
): number[] {
  return [...new Set([0, ...items.map((item) => minimumReadIntersectionRatio(item, container, viewport))])]
    .sort((left, right) => left - right);
}
