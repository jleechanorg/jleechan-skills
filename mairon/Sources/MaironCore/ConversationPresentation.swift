import Foundation

/// Placement from an already owned local turn, never provider content.
public struct LocalConversationPosition: Codable, Equatable, Sendable {
    public let sentAt: Int
    public let answerAt: Int?

    public init(sentAt: Int, answerAt: Int? = nil) {
        self.sentAt = sentAt
        self.answerAt = answerAt
    }
}

public struct ConversationDisplayRow: Identifiable, Equatable, Sendable {
    public enum Content: Equatable, Sendable {
        case relay(ThreadItem)
        case outgoing(UUID)
        case answer(UUID)
    }

    public let id: String
    public let timestamp: Int
    public let content: Content
}

public enum ConversationPresentation {
    public static func shouldRestoreDraft(focused: Bool, liveScope: String?, requestedScope: String) -> Bool {
        !focused || liveScope != requestedScope
    }

    public static func rows(relay: [ThreadItem], outgoing: [UUID], answers: [UUID],
                            positions: [UUID: LocalConversationPosition]) -> [ConversationDisplayRow] {
        func outgoingID(_ id: UUID) -> String { "outgoing:\(id.uuidString)" }
        func answerID(_ id: UUID) -> String { "answer:\(id.uuidString)" }

        func correlation(_ item: ThreadItem) -> (id: UUID, outgoing: Bool)? {
            if item.fromMe, item.origin == "mairon", let raw = item.turn?.id, let id = UUID(uuidString: raw) {
                return (id, true)
            }
            if !item.fromMe, let raw = item.turn?.answers, let id = UUID(uuidString: raw) {
                return (id, false)
            }
            return nil
        }
        func localKey(_ match: (id: UUID, outgoing: Bool)) -> String {
            match.outgoing ? outgoingID(match.id) : answerID(match.id)
        }
        let verifiedClaims = relay.compactMap(correlation).map(localKey)
        let claimCount = Dictionary(verifiedClaims.map { ($0, 1) }, uniquingKeysWith: +)
        let pendingIDs = Set(outgoing.map(outgoingID) + answers.map(answerID))
        let remote = relay.map { item -> ConversationDisplayRow in
            if let match = correlation(item), claimCount[localKey(match)] == 1,
               !pendingIDs.contains(localKey(match)), let placement = positions[match.id] {
                return ConversationDisplayRow(id: localKey(match),
                    timestamp: match.outgoing ? placement.sentAt : (placement.answerAt ?? item.ts), content: .relay(item))
            }
            // An absent or ambiguous relation never claims a local row's identity.
            return ConversationDisplayRow(id: "relay:\(item.guid)", timestamp: item.ts, content: .relay(item))
        }
        let pending = outgoing.compactMap { id -> ConversationDisplayRow? in
            guard let position = positions[id] else { return nil }
            return ConversationDisplayRow(id: outgoingID(id), timestamp: position.sentAt, content: .outgoing(id))
        }
        let cached = answers.compactMap { id -> ConversationDisplayRow? in
            guard let position = positions[id] else { return nil }
            return ConversationDisplayRow(id: answerID(id), timestamp: position.answerAt ?? position.sentAt, content: .answer(id))
        }
        return (remote + pending + cached).sorted { left, right in
            if left.timestamp != right.timestamp { return left.timestamp < right.timestamp }
            return left.id < right.id
        }
    }
}
