/** Near enough to follow newly appended rows, including fractional browser offsets. */
export function isChatNearTail({ scrollTop, scrollHeight, clientHeight }: {
  scrollTop: number;
  scrollHeight: number;
  clientHeight: number;
}): boolean {
  return clientHeight > 0 && scrollHeight - clientHeight - scrollTop <= 24;
}
