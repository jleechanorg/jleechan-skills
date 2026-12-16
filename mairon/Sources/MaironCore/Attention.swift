import Foundation

/// A device-local index of normalized incoming replies and authoritative review snapshots.
/// It does not read the transcript, request permissions or deliver alerts.
public struct Attention: Codable, Sendable {
    public struct Reply: Decodable {
        public let route: String
        public let revision: String?
        public let guid: String?
        public let turn: String?
        public let historical: Bool?
        public let read: Bool?
        public let retracted: Bool?

        public init(route: String, guid: String? = nil, turn: String? = nil, revision: String? = nil,
                    historical: Bool? = nil, read: Bool? = nil, retracted: Bool? = nil) {
            self.route = route
            self.revision = revision
            self.guid = guid
            self.turn = turn
            self.historical = historical
            self.read = read
            self.retracted = retracted
        }
    }

    public struct Decision: Decodable {
        public let workflow: String
        public let repository: String
        public let number: Int
        public let head: String
        public let actionable: Bool

        public init(workflow: String, repository: String, number: Int, head: String, actionable: Bool) {
            self.workflow = workflow
            self.repository = repository
            self.number = number
            self.head = head
            self.actionable = actionable
        }
    }

    private struct Seen: Codable, Sendable {
        var unread: Bool
        var retracted: Bool
    }

    private var scope = ""
    private var seededReplies = false
    private var seededDecisions = false
    private var replies: [String: Seen] = [:]
    private var aliases: [String: String] = [:]
    private var decisions: Set<String> = []
    private var seenDecisions: Set<String> = []

    public init() {}

    // An unbound reducer may be stored only when it has never observed data.
    func canPersist(for scope: String) -> Bool {
        self.scope == scope || (self.scope.isEmpty && !seededReplies && !seededDecisions
            && replies.isEmpty && aliases.isEmpty && decisions.isEmpty && seenDecisions.isEmpty)
    }

    private static func key(_ parts: String...) -> String {
        parts.map { "\($0.utf8.count):\($0)" }.joined()
    }

    public mutating func apply(scope: String, stale: Bool = false,
                               replies incoming: [Reply]? = nil, decisions snapshot: [Decision]? = nil)
    -> (unread: Int, decisions: Int, alerts: Int) {
        if self.scope != scope {
            self = Attention()
            self.scope = scope
        }
        var newReplies = Set<String>()
        var newDecisions = 0
        if !stale {
            for reply in incoming ?? [] {
                let turn = reply.turn.flatMap { $0.isEmpty ? nil : Self.key(reply.route, "turn", $0) }
                let guid = reply.guid.flatMap { $0.isEmpty ? nil : Self.key(reply.route, "guid", $0) }
                guard let id = guid ?? turn.map({ aliases[$0] ?? $0 }) else { continue }
                var stored = replies[id]
                if let guid, let turn, aliases[turn] == nil {
                    if let previous = replies.removeValue(forKey: turn) {
                        if let current = stored {
                            stored = Seen(unread: current.unread && previous.unread,
                                          retracted: current.retracted || previous.retracted)
                        } else { stored = previous }
                    }
                    if newReplies.remove(turn) != nil { newReplies.insert(guid) }
                    aliases[turn] = guid
                }
                var row = stored ?? Seen(unread: seededReplies && reply.historical != true, retracted: false)
                if stored == nil, row.unread { newReplies.insert(id) }
                if reply.retracted == true { row.retracted = true }
                if reply.read == true || row.retracted { row.unread = false }
                if !row.unread { newReplies.remove(id) }
                replies[id] = row
            }
            if incoming != nil { seededReplies = true }
            if let snapshot {
                decisions = Set(snapshot.filter(\.actionable).map {
                    Self.key($0.workflow, $0.repository, String($0.number), $0.head)
                })
                if seededDecisions { newDecisions = decisions.subtracting(seenDecisions).count }
                seenDecisions.formUnion(decisions)
                seededDecisions = true
            }
        }
        return (replies.values.filter(\.unread).count, decisions.count, newReplies.count + newDecisions)
    }
}
