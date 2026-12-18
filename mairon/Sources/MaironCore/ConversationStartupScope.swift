import Foundation

/// The identity of the last server-validated Instinct lane. A cached lane is for reading only.
public struct ConversationStartupScope: Equatable, Sendable {
    public let origin: String
    public let pairing: UUID
    public let revision: String

    public init?(origin: String, pairing: String?, revision: String?) {
        guard !origin.isEmpty, let pairing, let nonce = UUID(uuidString: pairing),
              let rev = revision, rev.utf8.count == 64,
              rev.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else { return nil }
        self.origin = origin
        self.pairing = nonce
        self.revision = rev
    }

    private var key: String { "\(origin)|\(pairing.uuidString.lowercased())|\(revision)" }
    public var threadKey: String { "mairon.thread.v2.\(key)" }
    public var draftKey: String { "mairon.threadDraft.v2.\(key)" }

    public func restore(from defaults: UserDefaults = .standard) -> (thread: ThreadStore, draft: String) {
        let thread = defaults.data(forKey: threadKey)
            .flatMap { try? JSONDecoder().decode(ThreadStore.self, from: $0) } ?? ThreadStore()
        return (thread, defaults.string(forKey: draftKey) ?? "")
    }
}

/// Accept only the latest destination discovery, including across a pairing reset.
public struct ConversationLaneDiscovery: Sendable {
    private var generation: UInt64 = 0

    public init() {}

    public mutating func begin() -> UInt64 {
        generation &+= 1
        return generation
    }

    public func isCurrent(_ request: UInt64) -> Bool { request == generation }
}
