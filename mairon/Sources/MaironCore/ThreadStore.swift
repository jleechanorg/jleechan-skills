import Foundation

public struct ThreadReaction: Codable, Sendable, Equatable, Hashable {
    public let type: String
    public let emoji: String?
    public let fromMe: Bool
    public let ts: Int

    private enum CodingKeys: String, CodingKey {
        case type, emoji, ts
        case fromMe = "from_me"
    }

    public init(type: String, emoji: String? = nil, fromMe: Bool = false, ts: Int = 0) {
        self.type = type
        self.emoji = emoji
        self.fromMe = fromMe
        self.ts = ts
    }
}

public struct ThreadQuote: Codable, Sendable, Equatable, Hashable {
    public let guid: String
    public let excerpt: String?

    public init(guid: String, excerpt: String? = nil) {
        self.guid = guid
        self.excerpt = excerpt
    }
}

public struct ThreadItemAttachment: Codable, Sendable, Equatable, Hashable, Identifiable {
    public let id: String
    public let kind: String
    public let mime: String
    public let name: String
    public let size: Int

    public init(id: String, kind: String, mime: String = "", name: String = "", size: Int = 0) {
        self.id = id
        self.kind = kind
        self.mime = mime
        self.name = name
        self.size = size
    }
}

public struct ThreadTurnRef: Codable, Sendable, Equatable, Hashable {
    public let id: String?
    public let state: String?
    public let answers: String?

    public init(id: String? = nil, state: String? = nil, answers: String? = nil) {
        self.id = id
        self.state = state
        self.answers = answers
    }
}

/// One message of the whole Messages conversation, as the relay reports it.
public struct ThreadItem: Codable, Sendable, Equatable, Identifiable {
    public let guid: String
    public let ts: Int
    public let fromMe: Bool
    public let text: String?
    public let replyTo: ThreadQuote?
    public let reactions: [ThreadReaction]
    public let attachments: [ThreadItemAttachment]
    public let edited: Bool
    public let retracted: Bool
    public let origin: String
    public let turn: ThreadTurnRef?
    public let truncated: Bool
    /// The reply's `Track:` id from the relay: a bead id, or "none" when no work was asked.
    public let track: String?

    public var id: String { guid }
    public var isPlaceholder: Bool { guid.hasPrefix(ThreadStore.placeholderPrefix) }

    /// "Tracked <id>" under a live Instinct answer with a tracking id; nil otherwise.
    /// The desktop app's trackLabel follows the same rule.
    public var trackCaption: String? {
        guard !fromMe, !retracted, let answer = turn?.answers, !answer.isEmpty,
              let track, track != "none" else { return nil }
        return "Tracked " + track
    }

    /// The relay's shape: "none", or 2 to 81 ASCII letters, digits, ".", "_" or "-"
    /// starting with a letter or digit. Anything else is dropped.
    static func validTrack(_ value: String?) -> String? {
        guard let value, let first = value.unicodeScalars.first else { return nil }
        if value == "none" { return value }
        let count = value.unicodeScalars.count
        func alnum(_ c: Unicode.Scalar) -> Bool {
            (0x61...0x7A).contains(c.value) || (0x41...0x5A).contains(c.value) || (0x30...0x39).contains(c.value)
        }
        guard (2...81).contains(count), alnum(first),
              value.unicodeScalars.allSatisfy({ alnum($0) || [0x2E, 0x5F, 0x2D].contains($0.value) })
        else { return nil }
        return value
    }

    private enum CodingKeys: String, CodingKey {
        case guid, ts, text, reactions, attachments, edited, retracted, origin, turn, truncated, track
        case fromMe = "from_me"
        case replyTo = "reply_to"
    }

    public init(
        guid: String,
        ts: Int,
        fromMe: Bool = false,
        text: String? = nil,
        replyTo: ThreadQuote? = nil,
        reactions: [ThreadReaction] = [],
        attachments: [ThreadItemAttachment] = [],
        edited: Bool = false,
        retracted: Bool = false,
        origin: String = "external",
        turn: ThreadTurnRef? = nil,
        truncated: Bool = false,
        track: String? = nil
    ) {
        self.guid = guid
        self.ts = ts
        self.fromMe = fromMe
        self.text = text
        self.replyTo = replyTo
        self.reactions = reactions
        self.attachments = attachments
        self.edited = edited
        self.retracted = retracted
        self.origin = origin
        self.turn = turn
        self.truncated = truncated
        self.track = Self.validTrack(track)
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        guid = try values.decode(String.self, forKey: .guid)
        ts = try values.decode(Int.self, forKey: .ts)
        fromMe = try values.decodeIfPresent(Bool.self, forKey: .fromMe) ?? false
        text = try values.decodeIfPresent(String.self, forKey: .text)
        replyTo = try values.decodeIfPresent(ThreadQuote.self, forKey: .replyTo)
        reactions = try values.decodeIfPresent([ThreadReaction].self, forKey: .reactions) ?? []
        attachments = try values.decodeIfPresent([ThreadItemAttachment].self, forKey: .attachments) ?? []
        edited = try values.decodeIfPresent(Bool.self, forKey: .edited) ?? false
        retracted = try values.decodeIfPresent(Bool.self, forKey: .retracted) ?? false
        origin = try values.decodeIfPresent(String.self, forKey: .origin) ?? "external"
        turn = try values.decodeIfPresent(ThreadTurnRef.self, forKey: .turn)
        truncated = try values.decodeIfPresent(Bool.self, forKey: .truncated) ?? false
        // A malformed track never rejects the item; it is dropped like a missing one.
        track = Self.validTrack(try? values.decodeIfPresent(String.self, forKey: .track))
    }
}

/// In-memory, exact-pairing metadata only. These IDs cannot address a Messages row.
public struct AppReplyLinkSnapshot: Codable, Sendable, Equatable {
    public struct Edge: Codable, Sendable, Equatable, Identifiable {
        public let childID: String
        public let parentID: String
        public let parentKind: String
        public var id: String { childID }
        private enum CodingKeys: String, CodingKey {
            case childID = "child_id"
            case parentID = "parent_id"
            case parentKind = "parent_kind"
        }
    }
    public let revision: String
    public let edges: [Edge]

    public func visibleEdges(for pairedRevision: String?) -> [Edge] {
        guard pairedRevision == revision, !revision.isEmpty, revision.utf8.count <= 128,
              edges.count <= 50, Set(edges.map(\.childID)).count == edges.count,
              edges.allSatisfy({ edge in
                  UUID(uuidString: edge.childID) != nil && UUID(uuidString: edge.parentID) != nil
                    && edge.childID != edge.parentID && ["message_id", "reply_id"].contains(edge.parentKind)
              }) else { return [] }
        return edges
    }
}

/// Session-local acceptance fence for logical links, separate from the physical thread cache.
public struct AppReplyLinkSession: Sendable {
    private var pairing: String?
    private var snapshot: AppReplyLinkSnapshot?
    public private(set) var generation = UUID()
    public init() {}

    public mutating func bind(_ currentPairing: String?) {
        guard pairing != currentPairing else { return }
        pairing = currentPairing
        generation = UUID()
        snapshot = nil
    }

    public mutating func accept(_ page: ThreadPage?, requestedAt requestGeneration: UUID,
                                currentPairing: String?) {
        bind(currentPairing)
        guard currentPairing != nil, generation == requestGeneration else { return }
        snapshot = page.flatMap { $0.stale || $0.reset ? nil : $0.appReplyLinks }
        if snapshot == nil { generation = UUID() } // A late page cannot undo a clear.
    }

    public func visibleEdges(pairing currentPairing: String?, revision: String?) -> [AppReplyLinkSnapshot.Edge] {
        guard currentPairing != nil, currentPairing == pairing else { return [] }
        return snapshot?.visibleEdges(for: revision) ?? []
    }
}

public struct ThreadPage: Codable, Sendable, Equatable {
    public let items: [ThreadItem]
    public let nextAfter: String?
    public let prevBefore: String?
    public let hasEarlier: Bool
    public let hasMore: Bool
    public let stale: Bool
    public let reset: Bool
    public let epoch: String
    public let appReplyLinks: AppReplyLinkSnapshot?

    private enum CodingKeys: String, CodingKey {
        case items, stale, reset, epoch
        case appReplyLinks = "app_reply_links"
        case nextAfter = "next_after"
        case prevBefore = "prev_before"
        case hasEarlier = "has_earlier"
        case hasMore = "has_more"
    }

    public init(
        items: [ThreadItem],
        nextAfter: String? = nil,
        prevBefore: String? = nil,
        hasEarlier: Bool = false,
        hasMore: Bool = false,
        stale: Bool = false,
        reset: Bool = false,
        epoch: String,
        appReplyLinks: AppReplyLinkSnapshot? = nil
    ) {
        self.appReplyLinks = appReplyLinks
        self.items = items
        self.nextAfter = nextAfter
        self.prevBefore = prevBefore
        self.hasEarlier = hasEarlier
        self.hasMore = hasMore
        self.stale = stale
        self.reset = reset
        self.epoch = epoch
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        appReplyLinks = try? values.decodeIfPresent(AppReplyLinkSnapshot.self, forKey: .appReplyLinks)
        items = try values.decode([ThreadItem].self, forKey: .items)
        nextAfter = try values.decodeIfPresent(String.self, forKey: .nextAfter)
        prevBefore = try values.decodeIfPresent(String.self, forKey: .prevBefore)
        hasEarlier = try values.decodeIfPresent(Bool.self, forKey: .hasEarlier) ?? false
        hasMore = try values.decodeIfPresent(Bool.self, forKey: .hasMore) ?? false
        stale = try values.decodeIfPresent(Bool.self, forKey: .stale) ?? false
        reset = try values.decodeIfPresent(Bool.self, forKey: .reset) ?? false
        epoch = try values.decode(String.self, forKey: .epoch)
    }
}

/// Which relay call produced a page; it decides which cursors the page may move.
public enum ThreadPageKind: String, Sendable {
    case newest, after, before, anchor
}

public struct ThreadRequest: Sendable, Equatable {
    public let kind: ThreadPageKind
    public let after: String?
    public let before: String?
    public let limit: Int
    public let waitMs: Int
}

public enum ThreadApplyResult: Sendable, Equatable {
    case applied
    /// The conversation changed underneath the cache: the store is empty and must reload the newest page.
    case restarted
}

/// The cached conversation. Items are keyed by message GUID, so a page delivered twice, a page that
/// overlaps another, or a re-emitted edit never produces a second bubble.
public struct ThreadStore: Codable, Sendable, Equatable {
    public static let placeholderPrefix = "turn:"
    public static let persistedLimit = 500
    public static let defaultLimit = 100
    public static let catchUpLimit = 200
    public static let longPollMs = 6000

    public private(set) var epoch: String?
    public private(set) var after: String?
    public private(set) var before: String?
    public private(set) var hasEarlier = false
    public private(set) var stale = false
    private var byGUID: [String: ThreadItem] = [:]
    private var moreWaiting = false
    private var retractedGUIDs: Set<String>?
    /// Final ledger states the relay confirmed for exact turn IDs in this chat. Later pages never
    /// re-send a cached header, so without this an answered turn keeps saying "no reply yet".
    private var settledTurns: [String: String]?

    private enum CodingKeys: String, CodingKey {
        case epoch, after, before, hasEarlier, stale, byGUID, retractedGUIDs, settledTurns
    }

    public init() {}

    /// Oldest first, ties broken by GUID, matching the relay's order.
    public var items: [ThreadItem] {
        byGUID.values.map(redactRetiredQuote).sorted { ($0.ts, $0.guid) < ($1.ts, $1.guid) }
    }

    public var isEmpty: Bool { byGUID.isEmpty }

    /// Correlation alone does not mean the relay has enough information to render a bubble.
    public func covers(turn id: UUID) -> Bool {
        let key = id.uuidString.lowercased()
        return byGUID.values.contains { $0.turn?.id?.lowercased() == key }
    }

    /// Only a visible outgoing row can replace the optimistic bubble. A retraction is an
    /// authoritative replacement, so the old text must not reappear in its place.
    public func coversVisibleOutgoing(turn id: UUID, hasText: Bool, attachmentCount: Int) -> Bool {
        let key = id.uuidString.lowercased()
        return byGUID.values.contains { item in
            guard item.fromMe, item.origin == "mairon", item.turn?.id?.lowercased() == key else { return false }
            if item.retracted { return true }
            let text = item.text?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return (!hasText || !text.isEmpty) && item.attachments.count >= attachmentCount
                && (!text.isEmpty || !item.attachments.isEmpty)
        }
    }

    /// An explicit outgoing tombstone must remove any local text, even if its reply isn't cached.
    public func retractedOutgoing(turn id: UUID) -> Bool {
        let key = id.uuidString.lowercased()
        return byGUID.values.contains {
            $0.fromMe && $0.origin == "mairon" && $0.retracted && $0.turn?.id?.lowercased() == key
        }
    }

    /// An incoming relay answer replaces cached text/media only when it can render them.
    public func coversVisibleIncomingAnswer(turn id: UUID, hasText: Bool, attachmentCount: Int) -> Bool {
        let key = id.uuidString.lowercased()
        return byGUID.values.contains { item in
            guard !item.fromMe, item.turn?.answers?.lowercased() == key else { return false }
            if item.retracted { return true }
            let text = item.text?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return (!hasText || !text.isEmpty) && item.attachments.count >= attachmentCount
                && (!text.isEmpty || !item.attachments.isEmpty)
        }
    }

    public func isRetracted(guid: String) -> Bool {
        byGUID[guid]?.retracted == true || retractedGUIDs?.contains(guid) == true
    }

    private func redactRetiredQuote(_ item: ThreadItem) -> ThreadItem {
        guard let quote = item.replyTo, quote.excerpt != nil, isRetracted(guid: quote.guid) else { return item }
        return ThreadItem(guid: item.guid, ts: item.ts, fromMe: item.fromMe, text: item.text,
                          replyTo: ThreadQuote(guid: quote.guid, excerpt: nil), reactions: item.reactions,
                          attachments: item.attachments, edited: item.edited, retracted: item.retracted,
                          origin: item.origin, turn: item.turn, truncated: item.truncated, track: item.track)
    }

    /// True when the store holds a message, without sorting the whole conversation.
    public func contains(guid: String) -> Bool { byGUID[guid] != nil }

    /// True when the Messages row for a handed-off draft is in the store: an outgoing message that
    /// was not sent by Mairon and whose first line is that draft's `MAIRON <id>` correlation header.
    public func covers(handedOff id: UUID) -> Bool {
        let header = ("MAIRON " + id.uuidString).lowercased()
        return byGUID.values.contains {
            $0.fromMe && $0.origin == "external" && !$0.isPlaceholder
                && ($0.text ?? "").components(separatedBy: "\n").first?
                    .trimmingCharacters(in: .whitespaces).lowercased() == header
        }
    }

    /// True when the store holds the peer's answer to the Mairon turn.
    public func answered(turn id: UUID) -> Bool {
        let key = id.uuidString.lowercased()
        return settledTurns?[key] == "replied" || byGUID.values.contains { $0.turn?.answers?.lowercased() == key }
    }

    /// Every awaiting Mairon turn in this cache that has a native iMessage reply edge to its own
    /// header row (the reply's thread originator is that exact row). These are the only turns a later
    /// page can't settle by itself, and the only ones worth asking the relay about. There is no cap;
    /// text, time and neighbouring rows play no part, and a turn with no such edge is never asked about.
    public func replyEdgeTurns() -> [UUID] {
        let targets = Set(byGUID.values.filter { !$0.fromMe && !$0.isPlaceholder && !$0.retracted }
            .compactMap { $0.replyTo?.guid })
        var seen = Set<String>(), ids = [UUID]()
        for item in items where item.fromMe && item.origin == "mairon" && !item.retracted && !item.isPlaceholder
            && targets.contains(item.guid) {
            guard let key = item.turn?.id?.lowercased(), let id = UUID(uuidString: key), seen.insert(key).inserted,
                  item.turn?.state == "pending" || item.turn?.state == "uncertain", !answered(turn: id) else { continue }
            ids.append(id)
        }
        return ids
    }

    /// Records the relay's own final state for one exact cached turn. Only "replied" and "removed"
    /// are final; anything else, or a turn this chat's cache doesn't hold, changes nothing.
    @discardableResult
    public mutating func settle(turn id: UUID, state: String) -> Bool {
        let key = id.uuidString.lowercased()
        guard state == "replied" || state == "removed", settledTurns?[key] == nil, covers(turn: id) else { return false }
        settledTurns = (settledTurns ?? [:]).merging([key: state]) { old, _ in old }
        applySettledTurns()
        return true
    }

    /// The older history has a cursor to continue from.
    public var canLoadEarlier: Bool { hasEarlier && before != nil }
    var needsAnchor: Bool { hasEarlier && before == nil }

    public func nextRequest(limit: Int = ThreadStore.defaultLimit, longPollMs: Int = ThreadStore.longPollMs) -> ThreadRequest {
        guard let after else {
            return ThreadRequest(kind: .newest, after: nil, before: nil, limit: limit, waitMs: 0)
        }
        if moreWaiting {
            return ThreadRequest(kind: .after, after: after, before: nil, limit: max(limit, Self.catchUpLimit), waitMs: 0)
        }
        if needsAnchor {
            return ThreadRequest(kind: .anchor, after: nil, before: nil, limit: limit, waitMs: 0)
        }
        return ThreadRequest(kind: .after, after: after, before: nil, limit: limit, waitMs: longPollMs)
    }

    public func earlierRequest(limit: Int = ThreadStore.defaultLimit) -> ThreadRequest? {
        guard hasEarlier, let before else { return nil }
        return ThreadRequest(kind: .before, after: nil, before: before, limit: limit, waitMs: 0)
    }

    @discardableResult
    public mutating func apply(_ page: ThreadPage, kind: ThreadPageKind) -> ThreadApplyResult {
        var kind = kind
        // A same-chat populated reset can reissue an incomplete representation of a
        // previously rendered row. Preserve matching known fields, not old missing rows.
        let sameEpochRetractions = epoch == page.epoch ? (retractedGUIDs ?? []).union(byGUID.values.filter(\.retracted).map(\.guid)) : []
        let resetSnapshot = page.reset && kind == .after && epoch == page.epoch ? byGUID : [:]
        // Final ledger states never move back, so a same-chat reset or a racing page keeps them.
        let keptSettled = epoch == page.epoch ? settledTurns : nil
        if let epoch, epoch != page.epoch {
            clear()
            guard kind == .newest else { return .restarted }
        }
        if page.reset && kind == .after {
            if page.items.isEmpty, epoch == page.epoch {
                // No replacement snapshot yet. Restart the cursor, not the visible conversation.
                invalidateCursors()
                return .restarted
            }
            clear()
            kind = .newest
        }
        epoch = page.epoch
        settledTurns = keptSettled
        retractedGUIDs = sameEpochRetractions.union(page.items.filter(\.retracted).map(\.guid))
        for item in page.items {
            if !item.retracted, isRetracted(guid: item.guid) { continue }
            // Ordinary older rows cannot replace fresher ones. An unsend is definitive.
            if kind == .before, byGUID[item.guid] != nil, !item.retracted { continue }
            let key = (item.turn?.id?.lowercased()).map { Self.placeholderPrefix + $0 }
            let previous = byGUID[item.guid] ?? resetSnapshot[item.guid]
                ?? key.flatMap { byGUID[$0] ?? resetSnapshot[$0] }
            byGUID[item.guid] = Self.preserveKnownOutgoingContent(item, from: previous)
        }
        byGUID = byGUID.mapValues(redactRetiredQuote)
        dropSettledPlaceholders()
        applySettledTurns()
        switch kind {
        case .newest:
            after = page.nextAfter
            before = page.prevBefore
            hasEarlier = page.hasEarlier
            stale = page.stale
            moreWaiting = page.hasMore
        case .after:
            if let next = page.nextAfter { after = next }
            stale = page.stale
            moreWaiting = page.hasMore
        case .before, .anchor:
            before = page.prevBefore
            hasEarlier = page.hasEarlier
        }
        return .applied
    }

    /// A rejected cursor is not a new conversation. Keep what was displayed until identity
    /// is confirmed or replaced by the next newest page.
    public mutating func invalidateCursors() {
        after = nil
        before = nil
        hasEarlier = false
        moreWaiting = false
        stale = true
    }

    /// A different epoch is a different conversation: don't carry the old cache across.
    public mutating func clear() {
        self = ThreadStore()
    }

    /// What is written to disk: the newest 500 items. Trimmed history is re-anchored on the next sync.
    public func persisted() -> ThreadStore {
        var copy = self
        copy.retractedGUIDs = (retractedGUIDs ?? []).union(byGUID.values.filter(\.retracted).map(\.guid))
        copy.byGUID = Dictionary(uniqueKeysWithValues: items.suffix(Self.persistedLimit).map { ($0.guid, $0) })
        let kept = Set(copy.byGUID.values.compactMap { $0.turn?.id?.lowercased() })
        copy.settledTurns = settledTurns?.filter { kept.contains($0.key) }
        guard byGUID.count > Self.persistedLimit else { return copy }
        copy.before = nil
        copy.hasEarlier = true
        return copy
    }

    private static func preserveKnownOutgoingContent(_ item: ThreadItem, from previous: ThreadItem?) -> ThreadItem {
        guard let previous, item.fromMe, previous.fromMe, previous.origin == "mairon",
              let previousID = previous.turn?.id else { return item }
        // A real relay tombstone can lose the header that established its turn ID.
        // Carry forward only verified same-GUID identity from this epoch, never the unsent body.
        if item.retracted, item.origin == "external", item.turn == nil,
           item.guid == previous.guid, !item.isPlaceholder, UUID(uuidString: previousID) != nil {
            return ThreadItem(guid: item.guid, ts: item.ts, fromMe: true, text: item.text,
                              replyTo: item.replyTo, reactions: item.reactions, attachments: item.attachments,
                              edited: item.edited, retracted: true, origin: "mairon", turn: ThreadTurnRef(id: previousID),
                              truncated: item.truncated)
        }
        guard item.origin == "mairon", item.turn?.id?.lowercased() == previousID.lowercased() else { return item }
        if item.retracted { return item }
        // A delayed same-epoch snapshot is not an undo of an authoritative unsend.
        if previous.retracted { return previous }
        let hasText = item.text?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false
        let text = hasText ? item.text : previous.text
        let attachments = item.attachments.count >= previous.attachments.count ? item.attachments : previous.attachments
        guard text != item.text || attachments != item.attachments else { return item }
        return ThreadItem(guid: item.guid, ts: item.ts, fromMe: item.fromMe, text: text,
                          replyTo: item.replyTo, reactions: item.reactions, attachments: attachments,
                          edited: item.edited, origin: item.origin, turn: item.turn, truncated: item.truncated,
                          track: item.track)
    }

    private mutating func applySettledTurns() {
        guard let settledTurns, !settledTurns.isEmpty else { return }
        for (guid, item) in byGUID where item.fromMe && item.origin == "mairon" {
            guard let turn = item.turn, let state = turn.id.flatMap({ settledTurns[$0.lowercased()] }),
                  turn.state != state else { continue }
            byGUID[guid] = ThreadItem(guid: item.guid, ts: item.ts, fromMe: item.fromMe, text: item.text,
                                      replyTo: item.replyTo, reactions: item.reactions, attachments: item.attachments,
                                      edited: item.edited, retracted: item.retracted, origin: item.origin,
                                      turn: ThreadTurnRef(id: turn.id, state: state, answers: turn.answers),
                                      truncated: item.truncated)
        }
    }

    private mutating func dropSettledPlaceholders() {
        let real = Set(byGUID.values.filter { !$0.isPlaceholder }.compactMap { $0.turn?.id?.lowercased() })
        for item in byGUID.values where item.isPlaceholder {
            if let id = item.turn?.id?.lowercased(), real.contains(id) { byGUID[item.guid] = nil }
        }
    }
}

/// Pacing for the thread poller: failures back off exponentially, an empty answer waits a beat.
public struct ThreadBackoff: Sendable, Equatable {
    public let base: Double
    public let maximum: Double
    public let idle: Double
    public private(set) var delay: Double

    public init(base: Double = 3, maximum: Double = 30, idle: Double = 0.5) {
        self.base = base
        self.maximum = maximum
        self.idle = idle
        delay = 0
    }

    public mutating func succeeded(empty: Bool) { delay = empty ? idle : 0 }
    public mutating func failed() { delay = min(maximum, max(base, delay * 2)) }
}

/// The saved app transcript is separate from native Messages rows and persistence.
public enum SavedHistorySide: String, Codable, Sendable {
    case message = "message_id"
    case answer = "reply_id"
}

public struct SavedHistoryEntry: Decodable, Identifiable, Sendable, Equatable {
    public let id: UUID
    public let acceptedAt: Double
    public let parentID: UUID?
    public let parentKind: SavedHistorySide?
    public let state: State
    public let text: String?
    public let answer: String?
    public enum State: String, Decodable, Sendable { case accepted, removed }
    enum CodingKeys: String, CodingKey {
        case id, state, text, answer
        case acceptedAt = "accepted_at"
        case parentID = "parent_id"
        case parentKind = "parent_kind"
    }
    public init(id: UUID, acceptedAt: Double, parentID: UUID? = nil, parentKind: SavedHistorySide? = nil,
                state: State = .accepted, text: String? = nil, answer: String? = nil) {
        self.id = id; self.acceptedAt = acceptedAt; self.parentID = parentID; self.parentKind = parentKind
        self.state = state; self.text = state == .removed ? nil : text; self.answer = state == .removed ? nil : answer
    }
    public init(from decoder: Decoder) throws {
        let row = try decoder.container(keyedBy: CodingKeys.self)
        let state = try row.decode(State.self, forKey: .state)
        let text = state == .accepted ? try row.decode(String.self, forKey: .text) : nil
        let answer = state == .accepted ? try row.decodeIfPresent(String.self, forKey: .answer) : nil
        self.init(id: try row.decode(UUID.self, forKey: .id), acceptedAt: try row.decode(Double.self, forKey: .acceptedAt),
                  parentID: try row.decodeIfPresent(UUID.self, forKey: .parentID),
                  parentKind: try row.decodeIfPresent(SavedHistorySide.self, forKey: .parentKind),
                  state: state, text: text, answer: answer)
        guard acceptedAt.isFinite, (parentID == nil) == (parentKind == nil),
              (text?.utf8.count ?? 0) <= 48_000, (answer?.utf8.count ?? 0) <= 64 * 1024
        else { throw InstinctClientError.invalidResponse }
    }
}

public struct SavedHistoryPage: Decodable, Sendable {
    public let revision: String
    public let snapshot: String
    public let entries: [SavedHistoryEntry]
    public let next: String?
    public init(revision: String, snapshot: String, entries: [SavedHistoryEntry], next: String?) {
        self.revision = revision; self.snapshot = snapshot; self.entries = entries; self.next = next
    }
}

public struct SavedHistoryAssembly: Sendable {
    public struct Row: Identifiable, Sendable {
        public var id: UUID { entry.id }
        public let entry: SavedHistoryEntry
        public let depth: Int
        public let unavailableParent: Bool
    }
    let revision: String
    private var snapshot: String?
    private var staged = [SavedHistoryEntry]()
    private var ids = Set<UUID>()
    private var cursors = Set<String>()
    private(set) public var complete: [SavedHistoryEntry]?
    public init(revision: String) { self.revision = revision }
    public mutating func add(_ page: SavedHistoryPage) throws -> String? {
        guard complete == nil, page.revision == revision, !page.snapshot.isEmpty,
              snapshot == nil || page.snapshot == snapshot
        else { throw InstinctClientError.invalidResponse }
        let newIDs = Set(page.entries.map(\.id))
        guard newIDs.count == page.entries.count, ids.isDisjoint(with: newIDs),
              page.next.map({ !$0.isEmpty && $0.utf8.count <= 256 && !cursors.contains($0) && !page.entries.isEmpty }) ?? true
        else { throw InstinctClientError.invalidResponse }
        snapshot = page.snapshot; staged.append(contentsOf: page.entries); ids.formUnion(newIDs)
        if let cursor = page.next { cursors.insert(cursor) }
        else { complete = staged; staged.removeAll(keepingCapacity: false) }
        return page.next
    }
    public static func rows(_ entries: [SavedHistoryEntry]) -> [Row] {
        let sorted = entries.sorted { ($0.acceptedAt, $0.id.uuidString) < ($1.acceptedAt, $1.id.uuidString) }
        let ids = Set(sorted.map(\.id))
        var children: [UUID: [SavedHistoryEntry]] = [:], visited = Set<UUID>(), result = [Row]()
        for entry in sorted {
            if let parent = entry.parentID, parent != entry.id, ids.contains(parent) { children[parent, default: []].append(entry) }
        }
        func visit(_ root: SavedHistoryEntry, unavailable: Bool) {
            var stack = [Row(entry: root, depth: 0, unavailableParent: unavailable)]
            while let next = stack.popLast() {
                guard visited.insert(next.id).inserted else { continue }
                result.append(next)
                for item in (children[next.id] ?? []).reversed() {
                    stack.append(Row(entry: item, depth: min(3, next.depth + 1), unavailableParent: false))
                }
            }
        }
        for root in sorted where root.parentID.map({ !ids.contains($0) }) ?? true { visit(root, unavailable: root.parentID != nil) }
        for unvisited in sorted where !visited.contains(unvisited.id) { visit(unvisited, unavailable: true) }
        return result
    }
}

public struct SavedHistoryReceipt: Decodable, Sendable {
    public let id: UUID
    public let revision: String
    public let state: String
}

/// Fair order for asking the relay about edge-backed turns: least recently asked first, then cache
/// order. There is no per-turn limit, so a turn the relay settles only after many feed pages is still
/// asked on a later page, and a turn that never settles can't crowd out the others.
public struct ReplyEdgeChecks: Sendable, Equatable {
    private var pass = 0
    private var lastAsked: [UUID: Int] = [:]
    public init() {}

    /// Up to `limit` of `ids`, skipping `excluding` (asks already in flight). Turns no longer
    /// awaiting drop out of the rotation.
    public mutating func take(_ ids: [UUID], limit: Int, excluding: Set<UUID> = []) -> [UUID] {
        let live = Set(ids)
        lastAsked = lastAsked.filter { live.contains($0.key) }
        guard limit > 0 else { return [] }
        let seen = lastAsked
        let picked = ids.enumerated()
            .filter { !excluding.contains($0.element) }
            .sorted { (seen[$0.element] ?? -1, $0.offset) < (seen[$1.element] ?? -1, $1.offset) }
            .prefix(limit).map { $0.element }
        guard !picked.isEmpty else { return [] }
        pass += 1
        for id in picked { lastAsked[id] = pass }
        return picked
    }
}

/// Asks the relay about edge-backed turns beside the thread feed, never inside it. The feed calls
/// `offer` after each page it already fetched; `offer` starts asks and returns at once, so a slow or
/// failing ask never holds up a page. At most `maxInFlight` asks run at a time, one per turn, chosen
/// in fair rotation; each answer is delivered on its own as soon as it arrives, and only when its
/// receipt names the exact turn asked about. A finished ask starts nothing by itself: the next ask
/// waits for the next page, so there is no timer and no loop of its own. `cancel()`, or releasing the
/// checker when the sync session ends, cancels every ask still in flight, delivery included; a
/// delivery already queued elsewhere is stopped by the sink's `SyncSessionFence`.
public actor ReplyEdgeChecker {
    public static let maxInFlight = 4
    public typealias Status = (UUID) async throws -> ThreadTurnRef
    public typealias Deliver = (UUID, String) async -> Void

    private let status: Status
    private let deliver: Deliver
    private var rotation = ReplyEdgeChecks()
    private var inFlight: [UUID: Task<Void, Never>] = [:]
    private var generation = 0

    public init(status: @escaping Status, deliver: @escaping Deliver) {
        self.status = status
        self.deliver = deliver
    }

    deinit { for task in inFlight.values { task.cancel() } }

    /// Starts asks for this page's candidates and returns the turns it started on.
    @discardableResult
    public func offer(_ candidates: [UUID]) -> [UUID] {
        let picked = rotation.take(candidates, limit: Self.maxInFlight - inFlight.count,
                                   excluding: Set(inFlight.keys))
        let status = status, current = generation
        for id in picked {
            inFlight[id] = Task { [weak self] in
                let receipt = try? await status(id)
                await self?.finish(id, receipt: receipt, generation: current)
            }
        }
        return picked
    }

    /// Turns with an ask in flight.
    public var asking: Set<UUID> { Set(inFlight.keys) }

    public func cancel() {
        generation += 1
        for task in inFlight.values { task.cancel() }
        inFlight = [:]
    }

    private func finish(_ id: UUID, receipt: ThreadTurnRef?, generation started: Int) async {
        guard started == generation else { return } // Superseded: cancelled or a new session.
        // The ask stays in flight until its delivery is over, so `cancel()` still reaches a delivery
        // that has started. The sink must also check its own session fence where it writes.
        if !Task.isCancelled, let receipt, receipt.id?.lowercased() == id.uuidString.lowercased(),
           let state = receipt.state {
            await deliver(id, state)
        }
        if started == generation { inFlight[id] = nil }
    }
}

/// Which sync session may still write. `begin` makes a new session current, so everything an earlier
/// session started is invalid from that moment, even at the same origin and pairing. `end` clears only
/// the session it names, so an old session's cleanup can't close its replacement. `commit` checks and
/// writes under one lock, so no `begin` or `end` can land between the check and the write. Call `end`
/// as soon as a session is cancelled, not only when it returns.
public final class SyncSessionFence: @unchecked Sendable {
    private let lock = NSRecursiveLock()
    private var current: UInt64 = 0
    private var issued: UInt64 = 0

    public init() {}

    public func begin() -> UInt64 {
        lock.lock(); defer { lock.unlock() }
        issued += 1
        current = issued
        return issued
    }

    public func end(_ session: UInt64) {
        lock.lock(); defer { lock.unlock() }
        if current == session { current = 0 }
    }

    public func isCurrent(_ session: UInt64) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return session != 0 && current == session
    }

    /// Runs `write` only while `session` is current; false means nothing was written.
    @discardableResult
    public func commit(_ session: UInt64, _ write: () -> Void) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard session != 0, current == session else { return false }
        write()
        return true
    }
}

/// Which saved snapshot a view shows. Only a complete read that started after the one on screen
/// replaces it, as a unit; a failed, partial, older or duplicate read leaves it alone. Clearing is
/// for unpairing, teardown and lost connection only.
public struct SavedHistoryView: Sendable, Equatable {
    public private(set) var entries = [SavedHistoryEntry]()
    public private(set) var ready = false
    private var started = 0
    private var shown = 0
    private var latestFailed = false
    public var needsConnection: Bool { latestFailed && !ready }
    public var showingStaleCopy: Bool { latestFailed && ready }
    public init() {}
    /// Call when a read starts; pass the number back with its result.
    public mutating func begin() -> Int { started &+= 1; return started }
    @discardableResult
    public mutating func accept(_ snapshot: [SavedHistoryEntry]?, read: Int) -> Bool {
        guard let snapshot, read > shown, read <= started else { return false }
        entries = snapshot; ready = true; shown = read
        // Older data can still be the newest complete snapshot, but it cannot
        // claim the latest refresh succeeded or remove its failure warning.
        if isLatest(read) { latestFailed = false }
        return true
    }
    public mutating func fail(read: Int) {
        guard isLatest(read), read > shown else { return }
        latestFailed = true
    }
    public mutating func clear() { entries = []; ready = false; shown = started; latestFailed = true }
    /// No read started after this one.
    public func isLatest(_ read: Int) -> Bool { read == started }
}
