import Foundation

/// Turns attention counts into the in-app badge and the one OS badge value to write.
/// It performs no OS call: the app writes `osWrite` and then calls `didApply(_:)`.
/// Only `confirmed` is persisted, so the first update after launch re-syncs the OS badge.
public struct AttentionBadge: Codable, Sendable {
    public struct Output: Equatable, Sendable {
        public let count: Int
        public let label: String?
        public let stale: Bool
        public let osWrite: Int?
    }

    public static let maxShown = 99

    public private(set) var confirmed = 0
    private var applied: Int? = nil

    private enum CodingKeys: String, CodingKey { case confirmed }

    public init() {}

    /// - Parameters:
    ///   - stale: the snapshot could not be confirmed; hold the last confirmed count.
    ///   - bindingActive: false after unpair, logout, route revocation or account change.
    ///   - allowed: the user's icon badge toggle and, on iOS, the OS badge permission
    ///     (for example `AttentionAuthorization.allowsBadge(optedIn:)`).
    public mutating func update(unread: Int? = nil, decisions: Int? = nil, stale: Bool = false,
                                bindingActive: Bool, allowed: Bool) -> Output {
        let isStale = bindingActive && stale
        if !bindingActive {
            confirmed = 0
        } else if !isStale, unread != nil || decisions != nil {
            confirmed = max(0, unread ?? 0) + max(0, decisions ?? 0)
        }
        let target = bindingActive && allowed ? min(confirmed, Self.maxShown) : 0
        let label: String? = confirmed == 0 ? nil
            : confirmed > Self.maxShown ? "\(Self.maxShown)+" : String(confirmed)
        return Output(count: confirmed, label: label, stale: isStale,
                      osWrite: target == applied ? nil : target)
    }

    /// Record the value the OS badge now shows, after a successful write.
    public mutating func didApply(_ value: Int) {
        applied = value
    }
}
