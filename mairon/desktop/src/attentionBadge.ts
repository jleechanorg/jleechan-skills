export type BadgeInput = {
  unread?: number;
  decisions?: number;
  /** The snapshot could not be confirmed; hold the last confirmed count. */
  stale?: boolean;
  /** False after unpair, logout, route revocation or account change. */
  bindingActive: boolean;
  /** The user's icon badge toggle and, where the platform needs it, OS permission. */
  allowed: boolean;
};
export type BadgeOutput = { count: number; label: string | null; stale: boolean; osWrite: number | null };
export type BadgeState = { confirmed: number };

const MAX_SHOWN = 99;

/**
 * Turns attention counts into the in-app badge and the one OS badge value to write.
 * It performs no OS call: the shell writes `osWrite` and then calls `didApply`.
 * Only `confirmed` is persisted, so the first update after launch re-syncs the OS badge.
 */
export class AttentionBadge {
  state: BadgeState;
  private applied: number | null = null;

  constructor(state: BadgeState = { confirmed: 0 }) { this.state = { confirmed: state.confirmed }; }

  update(input: BadgeInput): BadgeOutput {
    const hasCounts = input.unread !== undefined || input.decisions !== undefined;
    const stale = input.bindingActive && input.stale === true;
    if (!input.bindingActive) this.state.confirmed = 0;
    else if (!stale && hasCounts) {
      this.state.confirmed = Math.max(0, input.unread ?? 0) + Math.max(0, input.decisions ?? 0);
    }
    const count = this.state.confirmed;
    const target = input.bindingActive && input.allowed ? Math.min(count, MAX_SHOWN) : 0;
    return {
      count,
      label: count === 0 ? null : count > MAX_SHOWN ? `${MAX_SHOWN}+` : String(count),
      stale,
      osWrite: target === this.applied ? null : target,
    };
  }

  /** Record the value the OS badge now shows, after a successful write. */
  didApply(value: number) { this.applied = value; }
}
