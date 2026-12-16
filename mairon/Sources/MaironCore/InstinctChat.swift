import Foundation

public struct ChatLane: Codable, Identifiable, Sendable, Equatable, Hashable {
    public let id: String
    public let name: String
    public let kind: String
    public let online: Bool
    public let attachments: Bool?
    public let multipleAttachments: Bool?
    public let maxAttachments: Int?
    public let revision: String?
    public let attachmentKinds: [String]?
    public let threadedReplies: Bool?
    public let appHistory: Bool?
    /// Display name and email from the relay's machine-local destinations.json; absent when unset.
    public let accountName: String?
    public let accountEmail: String?

    private enum CodingKeys: String, CodingKey {
        case id, name, kind, online, attachments, revision
        case multipleAttachments = "multiple_attachments"
        case maxAttachments = "max_attachments"
        case attachmentKinds = "attachment_kinds"
        case threadedReplies = "threaded_replies"
        case appHistory = "app_history"
        case accountName = "account_name"
        case accountEmail = "account_email"
    }

    // Owner request: up to 20 attachments on a capable route; decode the
    // advertised HTTPS cap and retain legacy limits otherwise.
    public var attachmentLimit: Int {
        guard attachments == true else { return 0 }
        guard multipleAttachments == true, kind != "imessage" else { return 1 }
        guard kind == "https", let maxAttachments else { return 10 }
        return (1...20).contains(maxAttachments) ? maxAttachments : 1
    }

    /// "name · email", either part alone, or nil when neither is set.
    public var accountLabel: String? {
        let parts = [accountName, accountEmail].compactMap { $0 }.filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    public init(
        id: String,
        name: String,
        kind: String,
        online: Bool,
        attachments: Bool? = nil,
        multipleAttachments: Bool? = nil,
        maxAttachments: Int? = nil,
        revision: String? = nil,
        attachmentKinds: [String]? = nil,
        threadedReplies: Bool? = nil,
        appHistory: Bool? = nil,
        accountName: String? = nil,
        accountEmail: String? = nil
    ) {
        self.id = id
        self.name = name
        self.kind = kind
        self.online = online
        self.attachments = attachments
        self.multipleAttachments = multipleAttachments
        self.maxAttachments = maxAttachments
        self.revision = revision
        self.attachmentKinds = attachmentKinds
        self.threadedReplies = threadedReplies
        self.appHistory = appHistory
        self.accountName = accountName
        self.accountEmail = accountEmail
    }
}

/// Offline destination snapshots are scoped to the verified account binding.
public final class VerifiedLaneSnapshotStore: @unchecked Sendable {
    private let defaults: UserDefaults
    private let lock = NSLock()

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func load(origin: String, pairing: String) -> [ChatLane]? {
        guard let binding = UUID(uuidString: pairing), !origin.isEmpty else { return nil }
        lock.lock()
        defer { lock.unlock() }
        guard let data = defaults.data(forKey: Self.key(origin: origin, binding: binding)) else { return nil }
        return try? JSONDecoder().decode([ChatLane].self, from: data)
    }

    public func save(_ lanes: [ChatLane], origin: String, pairing: String) {
        guard let binding = UUID(uuidString: pairing), !origin.isEmpty,
              let data = try? JSONEncoder().encode(lanes) else { return }
        lock.lock()
        defer { lock.unlock() }
        defaults.set(data, forKey: Self.key(origin: origin, binding: binding))
    }

    private static func key(origin: String, binding: UUID) -> String {
        ["mairon.destinations.v2", origin, binding.uuidString.lowercased()]
            .map { "\($0.utf8.count):\($0)" }.joined()
    }
}

public struct ChatReplyTarget: Codable, Sendable, Equatable {
    public let lane: String
    public let kind: String
    public let id: String

    public init(lane: String, kind: String, id: String) {
        self.lane = lane
        self.kind = kind
        self.id = id
    }
}

public struct ChatMedia: Codable, Identifiable, Sendable, Equatable, Hashable {
    public let id: String
    public let kind: String
    public let label: String?

    public init(id: String, kind: String, label: String? = nil) {
        self.id = id
        self.kind = kind
        self.label = label
    }
}

public struct ChatUpload: Codable, Sendable, Equatable {
    public let name: String
    public let kind: String
    public let data: Data

    public init(name: String, kind: String, data: Data) {
        self.name = name
        self.kind = kind
        self.data = data
    }
}

public struct ChatTurn: Codable, Identifiable, Sendable, Equatable {
    public let id: UUID
    public let text: String
    public let reply: String?
    public let state: String
    public let lane: String?
    public let media: [ChatMedia]?
    public let messageID: String?
    public let replyID: String?

    private enum CodingKeys: String, CodingKey {
        case id, text, reply, state, lane, media
        case messageID = "message_id"
        case replyID = "reply_id"
    }
}

/// Local delivery state of one chat turn. A server snapshot never moves a turn backwards and a
/// failed status check never changes it, so a late or stale answer cannot undo what is known.
public struct ChatTurnTracker: Sendable, Equatable {
    public enum Phase: String, Sendable { case sending, waiting, uncertain, replied }

    public private(set) var phase: Phase
    public private(set) var reply: String?

    public init(phase: Phase = .sending) { self.phase = phase }

    public mutating func apply(_ turn: ChatTurn) {
        guard phase != .replied else { return }
        switch turn.state {
        case "replied":
            phase = .replied
            reply = turn.reply
        case "pending": phase = .waiting
        case "uncertain": if phase != .waiting { phase = .uncertain }
        default: break
        }
    }

    /// A transport error after dispatch is never a negative acknowledgment.
    public mutating func sendFailed() {
        if phase == .sending { phase = .uncertain }
    }

    /// Checks status until the turn is replied or the task is cancelled. A failed check backs off
    /// and retries; it never ends the wait.
    public static func settle(
        _ start: ChatTurnTracker,
        status: @Sendable () async throws -> ChatTurn,
        sleep: @Sendable (Double) async throws -> Void,
        base: Double,
        maximum: Double
    ) async -> ChatTurnTracker {
        var tracker = start
        var delay = base
        while tracker.phase != .replied {
            do { try await sleep(delay) } catch { break }
            do {
                tracker.apply(try await status())
                delay = base
            } catch {
                delay = min(maximum, max(base, delay * 2))
            }
        }
        return tracker
    }
}

/// Dedicated Mac Messages origin and credential. No supervisor or model fallback.
public struct InstinctChatClient: Sendable {
    let endpoint: URL
    public var origin: String { endpoint.absoluteString }
    private static let service = "org.mairon.instinct.chat"
    private static let originKey = "instinctChatOrigin"
    private let pairingNonce: String?

    init(endpoint: URL, pairingNonce: String? = nil) {
        self.endpoint = endpoint
        self.pairingNonce = pairingNonce
    }

    /// Nonsecret pairing state only. Refuse links while a new transfer awaits consumption.
    public var currentReplyPairing: String? {
        let defaults = UserDefaults.standard
        guard let nonce = pairingNonce, UUID(uuidString: nonce) != nil,
              defaults.string(forKey: "instinctChatPairingNonce") == nonce,
              defaults.string(forKey: Self.originKey).flatMap(PendingWorkSubmission.validatedEndpoint) == origin,
              !FileManager.default.fileExists(atPath: URL.cachesDirectory.appending(path: "mairon-chat.json").path),
              KeychainCredentialStore(endpoint: endpoint, service: Self.service).existsWithoutReadingValue()
        else { return nil }
        return nonce
    }

    static let maxLaneBytes = 128
    static let maxTextBytes = 64 * 1024
    static let maxMediaBytes = 32 * 1024 * 1024
    static let maxAttachmentIDBytes = 256
    static let maxUploadNameBytes = 255
    // Owner request: support up to 20 attachments; this is the per-message ceiling.
    static let maxUploadCount = 20
    static let maxThreadIDBytes = 256
    static let maxTurnMediaCount = 32
    static let maxThreadItems = 200
    /// A page holds up to `limit` new rows plus re-emitted edits, tapback targets and placeholders.
    static let maxThreadPageItems = 500
    static let maxThreadWaitMs = 10_000
    static let maxThreadGUIDBytes = 128
    static let maxItemAttachments = 32
    static let maxItemReactions = 64
    static let maxExcerptBytes = 1024
    static let latestThreadTimestamp = 4_102_444_800_000

    public static func paired() -> Self? {
        let defaults = UserDefaults.standard
        let file = URL.cachesDirectory.appending(path: "mairon-chat.json")
        if FileManager.default.fileExists(atPath: file.path) {
            do {
                let transfer = try DevicePairing.consume(file) { endpoint, token in
                    try KeychainCredentialStore(endpoint: endpoint, service: service).save(token)
                }
                defaults.set(transfer.nonce, forKey: "instinctChatPairingNonce")
                defaults.set(transfer.endpoint.absoluteString, forKey: originKey)
            } catch { return nil }
        }
        guard let value = defaults.string(forKey: originKey),
              let origin = PendingWorkSubmission.validatedEndpoint(value),
              let url = URL(string: origin),
              (try? KeychainCredentialStore(endpoint: url, service: service).read()) != nil else { return nil }
        return Self(endpoint: url, pairingNonce: defaults.string(forKey: "instinctChatPairingNonce"))
    }

    public func lanes() async throws -> [ChatLane] {
        let data = try await fetch(lanesRequest())
        return try Self.decodeLanes(data)
    }

    public func send(id: UUID, text: String, lane: String = "instinct", attachment: ChatUpload? = nil, revision: String? = nil, replyTo: ChatReplyTarget? = nil) async throws -> ChatTurn {
        try await perform(
            id: id,
            text: text,
            lane: lane,
            uploads: attachment.map { [$0] } ?? [],
            revision: revision,
            replyTo: replyTo
        )
    }

    public func send(id: UUID, text: String, lane: String = "instinct", attachments: [ChatUpload], revision: String? = nil, replyTo: ChatReplyTarget? = nil) async throws -> ChatTurn {
        try await perform(id: id, text: text, lane: lane, uploads: attachments, revision: revision, replyTo: replyTo)
    }

    public func status(id: UUID, lane: String = "instinct") async throws -> ChatTurn {
        try await perform(id: id, text: nil, lane: lane)
    }

    /// The relay's exact state for one turn the Instinct thread shows, whether it is an ordinary
    /// Instinct turn or a Saved Mairon turn. One request serves both: the relay's status op checks the
    /// lane's current revision for every turn and, for a Saved Mairon turn, also that the turn was
    /// accepted at that revision, so nothing is guessed and no revision check is skipped. It is sent
    /// only under the current pairing, like the other Saved Mairon requests. The reply is either an
    /// ordinary turn or a Saved Mairon receipt; each is checked for this exact turn, lane and revision.
    public func threadTurnStatus(id: UUID, revision: String, pairing: String) async throws -> ThreadTurnRef {
        let (data, response) = try await savedResponse(try Self.threadTurnStatusFields(id: id, revision: revision),
                                                       pairing: pairing)
        try Self.validateStatus(response.statusCode)
        return try Self.decodeThreadTurnStatus(data, id: id, revision: revision)
    }

    static func threadTurnStatusFields(id: UUID, revision: String) throws -> [String: Any] {
        guard revision.utf8.count == 64, revision.allSatisfy({ $0.isHexDigit && !$0.isUppercase })
        else { throw InstinctClientError.invalidResponse }
        return ["op": "status", "lane": "instinct", "id": id.uuidString.lowercased(),
                "revision": revision, "wait_ms": 6000]
    }

    /// The exact bytes `threadTurnStatus` sends, for tests.
    func threadTurnStatusRequest(id: UUID, revision: String) throws -> URLRequest {
        try Self.jsonRequest(url: endpoint.appending(path: "v1/chat"),
                             body: Self.threadTurnStatusFields(id: id, revision: revision))
    }

    static func decodeThreadTurnStatus(_ data: Data, id: UUID, revision: String) throws -> ThreadTurnRef {
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { throw InstinctClientError.invalidResponse }
        let key = id.uuidString.lowercased()
        guard object["revision"] != nil else {
            // An ordinary Instinct turn: the relay's public turn, decoded as every status reply is.
            let turn = try decode(data, id: id, text: nil, lane: "instinct")
            return ThreadTurnRef(id: key, state: turn.state)
        }
        // A Saved Mairon receipt: the relay names the turn, lane and revision it answered for.
        struct Saved: Decodable {
            let id: UUID, lane: String, revision: String, state: String
            let message_id: String?, reply_id: String?
        }
        let saved = try JSONDecoder().decode(Saved.self, from: data)
        guard saved.id == id, saved.lane == "instinct", saved.revision == revision,
              ["pending", "uncertain", "replied", "removed"].contains(saved.state),
              saved.message_id == nil || saved.message_id == key,
              saved.reply_id == nil || saved.reply_id == key + ":reply",
              saved.state != "replied" || saved.reply_id == key + ":reply"
        else { throw InstinctClientError.invalidResponse }
        return ThreadTurnRef(id: key, state: saved.state)
    }

    /// One page of the whole Instinct conversation, including messages sent outside Mairon.
    public func thread(_ request: ThreadRequest) async throws -> ThreadPage {
        try await thread(after: request.after, before: request.before, limit: request.limit, waitMs: request.waitMs)
    }

    public func thread(after: String? = nil, before: String? = nil, limit: Int = 100, waitMs: Int = 0) async throws -> ThreadPage {
        let request = try threadRequest(after: after, before: before, limit: limit, waitMs: waitMs)
        let (data, response) = try await fetchResponse(request)
        try Self.validateThreadStatus(response.statusCode, data: data)
        return try Self.decodeThread(data)
    }

    public func savedHistory(revision: String, pairing: String, cursor: String? = nil) async throws -> SavedHistoryPage {
        var fields: [String: Any] = ["op": "app_history", "lane": "instinct", "revision": revision]
        if let cursor { fields["cursor"] = cursor }
        let (data, response) = try await savedResponse(fields, pairing: pairing)
        try Self.validateStatus(response.statusCode)
        let page = try JSONDecoder().decode(SavedHistoryPage.self, from: data)
        guard page.revision == revision else { throw InstinctClientError.invalidResponse }
        return page
    }

    public func savedSend(id: UUID, revision: String, pairing: String, text: String,
                          parent: UUID? = nil, side: SavedHistorySide? = nil) async throws -> SavedHistoryReceipt {
        guard (parent == nil) == (side == nil), parent != id,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, text.unicodeScalars.count <= 12_000
        else { throw InstinctClientError.invalidResponse }
        var fields: [String: Any] = ["op": "app_send", "lane": "instinct", "revision": revision,
                                    "id": id.uuidString.lowercased(), "text": text]
        if let parent, let side {
            fields["reply_to"] = ["lane": "instinct", "kind": side.rawValue,
                                  "id": parent.uuidString.lowercased() + (side == .answer ? ":reply" : "")]
        }
        let (data, response) = try await savedResponse(fields, pairing: pairing)
        if response.statusCode == 409 || response.statusCode == 503 {
            struct NotSent: Decodable { let not_sent: Bool; let id: UUID; let lane: String }
            if let refusal = try? JSONDecoder().decode(NotSent.self, from: data), refusal.not_sent,
               refusal.id == id, refusal.lane == "instinct" { throw InstinctClientError.notSent }
        }
        return try Self.savedReceipt(data, response, id: id, revision: revision)
    }

    public func savedMutation(id: UUID, revision: String, pairing: String, remove: Bool) async throws -> SavedHistoryReceipt {
        let (data, response) = try await savedResponse(["op": remove ? "app_remove" : "status", "lane": "instinct",
            "revision": revision, "id": id.uuidString.lowercased()], pairing: pairing)
        return try Self.savedReceipt(data, response, id: id, revision: revision)
    }

    private static func savedReceipt(_ data: Data, _ response: HTTPURLResponse, id: UUID, revision: String) throws -> SavedHistoryReceipt {
        try validateStatus(response.statusCode)
        let receipt = try JSONDecoder().decode(SavedHistoryReceipt.self, from: data)
        guard receipt.id == id, receipt.revision == revision,
              ["pending", "replied", "removed", "uncertain"].contains(receipt.state) else { throw InstinctClientError.invalidResponse }
        return receipt
    }

    private func savedResponse(_ fields: [String: Any], pairing: String) async throws -> (Data, HTTPURLResponse) {
        guard currentReplyPairing == pairing else { throw InstinctClientError.missingCredential }
        let request = try authenticated(Self.jsonRequest(url: endpoint.appending(path: "v1/chat"), body: fields))
        guard currentReplyPairing == pairing else { throw InstinctClientError.missingCredential }
        let (data, response) = try await Self.session.data(for: request)
        guard currentReplyPairing == pairing, let http = response as? HTTPURLResponse, http.url == request.url,
              data.count <= 1536 * 1024 else { throw InstinctClientError.invalidResponse }
        return (data, http)
    }

    public func threadMedia(guid: String, attachment: ThreadItemAttachment) async throws -> Data {
        let request = try threadMediaRequest(guid: guid, attachment: attachment)
        return try await fetchMedia(request, kind: attachment.kind)
    }

    public func media(lane: String, id: UUID, attachment: ChatMedia) async throws -> Data {
        let request = try mediaRequest(lane: lane, id: id, attachment: attachment)
        return try await fetchMedia(request, kind: attachment.kind)
    }

    func request(id: UUID, text: String?, lane: String = "instinct", attachment: ChatUpload? = nil, revision: String? = nil, replyTo: ChatReplyTarget? = nil) throws -> URLRequest {
        try makeRequest(
            id: id,
            text: text,
            lane: lane,
            uploads: attachment.map { [$0] } ?? [],
            revision: revision,
            replyTo: replyTo
        )
    }

    func request(id: UUID, text: String?, lane: String = "instinct", attachments: [ChatUpload], revision: String? = nil, replyTo: ChatReplyTarget? = nil) throws -> URLRequest {
        try makeRequest(id: id, text: text, lane: lane, uploads: attachments, revision: revision, replyTo: replyTo)
    }

    private func makeRequest(
        id: UUID,
        text: String?,
        lane: String,
        uploads: [ChatUpload],
        revision: String?,
        replyTo: ChatReplyTarget? = nil
    ) throws -> URLRequest {
        try Self.validateLane(lane)
        if text == nil && !uploads.isEmpty { throw InstinctClientError.invalidResponse }
        if text == nil && replyTo != nil { throw InstinctClientError.invalidResponse }
        if let text, text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, uploads.isEmpty {
            throw InstinctClientError.invalidResponse
        }
        if let text, text.utf8.count > Self.maxTextBytes {
            throw InstinctClientError.invalidResponse
        }
        guard uploads.count <= Self.maxUploadCount else {
            throw InstinctClientError.invalidResponse
        }
        var uploadBytes = 0
        for upload in uploads {
            try Self.validate(upload)
            let (total, overflow) = uploadBytes.addingReportingOverflow(upload.data.count)
            guard !overflow, total <= Self.maxMediaBytes else {
                throw InstinctClientError.invalidResponse
            }
            uploadBytes = total
        }
        if let replyTo {
            try Self.validate(replyTo)
            guard replyTo.lane == lane else { throw InstinctClientError.invalidResponse }
        }
        var body: [String: Any] = ["op": text == nil ? "status" : "send", "id": id.uuidString.lowercased()]
        body["lane"] = lane
        if let revision { body["revision"] = revision }
        if text == nil && lane == "instinct" { body["wait_ms"] = 6000 }
        body["text"] = text
        if let replyTo {
            body["reply_to"] = ["lane": replyTo.lane, "kind": replyTo.kind, "id": replyTo.id]
        }
        let encodedUploads = uploads.map { upload in
            [
                "name": upload.name,
                "kind": upload.kind,
                "data": upload.data.base64EncodedString(),
            ]
        }
        if encodedUploads.count == 1, let attachment = encodedUploads.first {
            body["attachment"] = attachment
        } else if encodedUploads.count > 1 {
            body["attachments"] = encodedUploads
        }
        return try Self.jsonRequest(url: endpoint.appending(path: "v1/chat"), body: body)
    }

    func lanesRequest() throws -> URLRequest {
        try Self.jsonRequest(url: endpoint.appending(path: "v1/chat"), body: ["op": "lanes"])
    }

    func threadRequest(after: String?, before: String?, limit: Int, waitMs: Int) throws -> URLRequest {
        guard after == nil || before == nil else { throw InstinctClientError.invalidResponse }
        var body: [String: Any] = ["op": "thread", "lane": "instinct", "limit": min(max(limit, 1), Self.maxThreadItems)]
        if let after {
            try Self.validateCursor(after)
            body["after"] = after
            // The relay only holds a request open when there is a cursor to compare against.
            if waitMs > 0 { body["wait_ms"] = min(waitMs, Self.maxThreadWaitMs) }
        }
        if let before {
            try Self.validateCursor(before)
            body["before"] = before
        }
        return try Self.jsonRequest(url: endpoint.appending(path: "v1/chat"), body: body)
    }

    func threadMediaRequest(guid: String, attachment: ThreadItemAttachment) throws -> URLRequest {
        try Self.validateThreadID(guid)
        guard !attachment.id.isEmpty, attachment.id.utf8.count <= Self.maxAttachmentIDBytes,
              ["image", "video", "file"].contains(attachment.kind)
        else { throw InstinctClientError.invalidResponse }
        let body = ["op": "media", "lane": "instinct", "guid": guid, "attachment": attachment.id]
        return try Self.jsonRequest(url: endpoint.appending(path: "v1/chat"), body: body)
    }

    func mediaRequest(lane: String, id: UUID, attachment: ChatMedia) throws -> URLRequest {
        try Self.validateLane(lane)
        try Self.validate(attachment)
        let body = [
            "op": "media",
            "lane": lane,
            "id": id.uuidString.lowercased(),
            "attachment": attachment.id
        ]
        return try Self.jsonRequest(url: endpoint.appending(path: "v1/chat"), body: body)
    }

    private static func jsonRequest(url: URL, body: [String: Any]) throws -> URLRequest {
        var req = URLRequest(url: url, timeoutInterval: 25)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        guard JSONSerialization.isValidJSONObject(body) else { throw InstinctClientError.invalidResponse }
        // Keep Base64 wire size within the relay's unescaped envelope budget.
        req.httpBody = try JSONSerialization.data(withJSONObject: body, options: .withoutEscapingSlashes)
        return req
    }

    static func decode(_ data: Data, id: UUID, text: String?, lane: String? = nil) throws -> ChatTurn {
        let turn = try JSONDecoder().decode(ChatTurn.self, from: data)
        guard turn.id == id, text == nil || text == turn.text,
              turn.text.utf8.count <= maxTextBytes,
              (turn.reply?.utf8.count ?? 0) <= maxTextBytes,
              turn.lane == nil || turn.lane == lane,
              ["pending", "replied", "uncertain"].contains(turn.state),
              turn.state == "replied" ? turn.reply?.isEmpty == false : turn.reply == nil,
              (turn.media?.count ?? 0) <= maxTurnMediaCount,
              [turn.messageID, turn.replyID].compactMap({ $0 }).allSatisfy({
                  !$0.isEmpty
                      && $0.utf8.count <= maxThreadIDBytes
                      && !$0.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
              }),
              turn.media?.allSatisfy({ (try? Self.validate($0)) != nil }) ?? true
        else { throw InstinctClientError.invalidResponse }
        return turn
    }

    static func validateThreadStatus(_ status: Int, data: Data) throws {
        guard status == 400 else { return try validateStatus(status) }
        struct Failure: Decodable { let error: String?; let code: String? }
        let failure = try? JSONDecoder().decode(Failure.self, from: data)
        if failure?.code == "thread_invalid" { throw InstinctClientError.threadInvalid }
        if failure?.error == "invalid operation" { throw InstinctClientError.threadUnsupported }
        throw InstinctClientError.server(400)
    }

    static func decodeThread(_ data: Data) throws -> ThreadPage {
        let page = try JSONDecoder().decode(ThreadPage.self, from: data)
        guard page.items.count <= maxThreadPageItems,
              Set(page.items.map(\.guid)).count == page.items.count,
              !page.epoch.isEmpty, page.epoch.utf8.count <= maxThreadGUIDBytes,
              (page.nextAfter.map { (try? validateCursor($0)) != nil } ?? true),
              (page.prevBefore.map { (try? validateCursor($0)) != nil } ?? true),
              !page.hasMore || page.nextAfter != nil,
              page.items.allSatisfy(isValid)
        else { throw InstinctClientError.invalidResponse }
        return page
    }

    private static func isValid(_ item: ThreadItem) -> Bool {
        (try? validateThreadID(item.guid)) != nil
            && item.ts > 0 && item.ts < latestThreadTimestamp
            && (item.text?.utf8.count ?? 0) <= maxTextBytes
            && item.attachments.count <= maxItemAttachments
            && item.reactions.count <= maxItemReactions
            && item.attachments.allSatisfy { validID($0.id, max: maxAttachmentIDBytes)
                && ["image", "video", "file"].contains($0.kind) }
            && (item.replyTo.map { validID($0.guid, max: maxThreadGUIDBytes)
                && ($0.excerpt?.utf8.count ?? 0) <= maxExcerptBytes } ?? true)
            && ((item.turn?.id).map { validID($0, max: maxThreadIDBytes) } ?? true)
    }

    private static func validID(_ value: String, max: Int) -> Bool {
        !value.isEmpty && value.utf8.count <= max && !hasControl(value)
    }

    private static func hasControl(_ value: String) -> Bool {
        value.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
    }

    private static func validateThreadID(_ value: String) throws {
        guard validID(value, max: maxThreadGUIDBytes) else { throw InstinctClientError.invalidResponse }
    }

    private static func validateCursor(_ value: String) throws {
        let parts = value.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0] == "v3",
              (1...15).contains(parts[1].count), parts[1].allSatisfy(\.isASCII), parts[1].allSatisfy(\.isNumber),
              parts[2].count == 16, parts[2].allSatisfy({ $0.isASCII && ($0.isNumber || ("a"..."f").contains($0)) })
        else { throw InstinctClientError.invalidResponse }
    }

    static func decodeLanes(_ data: Data) throws -> [ChatLane] {
        struct Response: Decodable { let lanes: [ChatLane] }
        let lanes = try JSONDecoder().decode(Response.self, from: data).lanes
        guard lanes.count <= 100,
              lanes.allSatisfy({
                  !$0.id.isEmpty
                      && $0.id.utf8.count <= maxLaneBytes
                      && !$0.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                      && !$0.kind.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                      && ($0.attachmentKinds.map {
                          $0.count <= 3
                              && Set($0).count == $0.count
                              && $0.allSatisfy { ["image", "video", "file"].contains($0) }
                      } ?? true)
              }),
              Set(lanes.map(\.id)).count == lanes.count
        else { throw InstinctClientError.invalidResponse }
        return lanes
    }

    private static func validateLane(_ lane: String) throws {
        guard !lane.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              lane.utf8.count <= maxLaneBytes else { throw InstinctClientError.invalidResponse }
    }

    private static func validate(_ target: ChatReplyTarget) throws {
        guard !target.lane.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              target.lane.utf8.count <= maxLaneBytes,
              ["reply_id", "message_id"].contains(target.kind),
              !target.id.isEmpty,
              target.id.trimmingCharacters(in: .whitespacesAndNewlines) == target.id,
              target.id.utf8.count <= maxThreadIDBytes,
              !target.id.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
        else { throw InstinctClientError.invalidResponse }
    }

    private static func validate(_ attachment: ChatMedia) throws {
        guard !attachment.id.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              attachment.id.utf8.count <= maxAttachmentIDBytes,
              ["image", "video", "file"].contains(attachment.kind),
              attachment.label.map({ ["before", "after"].contains($0) }) ?? true
        else { throw InstinctClientError.invalidResponse }
    }

    private static func validate(_ upload: ChatUpload) throws {
        let filename = upload.name
        let trimmed = filename.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed == filename, filename != ".", filename != "..",
              filename.utf8.count <= maxUploadNameBytes,
              !filename.contains("/"), !filename.contains("\\"),
              !filename.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
              ["image", "video", "file"].contains(upload.kind),
              !upload.data.isEmpty, upload.data.count <= maxMediaBytes
        else { throw InstinctClientError.invalidResponse }
    }

    static func validateMediaResponse(_ data: Data, contentType: String?, contentLength: Int?, kind: String) throws -> Data {
        let normalizedType = contentType?
            .split(separator: ";", maxSplits: 1).first
            .map(String.init)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        guard ["image", "video", "file"].contains(kind), !data.isEmpty, data.count <= maxMediaBytes,
              contentLength.map({ $0 > 0 && $0 <= maxMediaBytes }) ?? true,
              let normalizedType,
              kind == "file" ? normalizedType == "application/octet-stream" :
                (normalizedType.hasPrefix("\(kind)/") && normalizedType.count > kind.count + 1)
        else { throw InstinctClientError.invalidResponse }
        return data
    }

    static func validateStatus(_ status: Int) throws {
        guard status == 200 else { throw InstinctClientError.server(status) }
    }

    static func validateSendStatus(_ status: Int, data: Data, id: UUID, lane: String) throws {
        guard status == 503 || status == 409 || status == 422 else { return try validateStatus(status) }
        struct NotSent: Decodable { let not_sent: Bool; let id: String; let lane: String }
        if let response = try? JSONDecoder().decode(NotSent.self, from: data),
           response.not_sent, UUID(uuidString: response.id) == id, response.lane == lane {
            if status == 503 { throw InstinctClientError.notSent }
            throw InstinctClientError.confirmedSendRefusal(status)
        }
        throw InstinctClientError.server(status)
    }

    private static let session = URLSession(configuration: .ephemeral, delegate: RedirectBlocker(), delegateQueue: nil)

    public func ping() async throws {
        let nonce = UserDefaults.standard.string(forKey: "instinctChatPairingNonce")
        var req = URLRequest(url: endpoint.appending(path: "v1/chat"), timeoutInterval: 10)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(["op": "ping"])
        let data = try await fetch(req)
        guard try JSONDecoder().decode([String: Bool].self, from: data)["ok"] == true
        else { throw InstinctClientError.invalidResponse }
        if let nonce, origin == UserDefaults.standard.string(forKey: Self.originKey) {
            let result = URL.cachesDirectory.appending(path: "mairon-chat-result.json")
            try? JSONEncoder().encode(["nonce": nonce, "status": "connected"]).write(to: result, options: .atomic)
        }
    }

    private func perform(
        id: UUID,
        text: String?,
        lane: String,
        uploads: [ChatUpload] = [],
        revision: String? = nil,
        replyTo: ChatReplyTarget? = nil
    ) async throws -> ChatTurn {
        let req = try makeRequest(
            id: id,
            text: text,
            lane: lane,
            uploads: uploads,
            revision: revision,
            replyTo: replyTo
        )
        let (data, response) = try await fetchResponse(req)
        if text != nil {
            try Self.validateSendStatus(response.statusCode, data: data, id: id, lane: lane)
        } else {
            try Self.validateStatus(response.statusCode)
        }
        return try Self.decode(data, id: id, text: text, lane: lane)
    }

    func fetch(_ input: URLRequest) async throws -> Data {
        let (data, response) = try await fetchResponse(input)
        try Self.validateStatus(response.statusCode)
        return data
    }

    private func fetchResponse(_ input: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let req = try authenticated(input)
        let (data, response) = try await Self.session.data(for: req)
        guard let http = response as? HTTPURLResponse, http.url == req.url
        else { throw InstinctClientError.invalidResponse }
        return (data, http)
    }

    private func fetchMedia(_ input: URLRequest, kind: String) async throws -> Data {
        let (data, http) = try await fetchResponse(input)
        try Self.validateStatus(http.statusCode)
        return try Self.validateMediaResponse(
            data,
            contentType: http.value(forHTTPHeaderField: "Content-Type"),
            contentLength: http.value(forHTTPHeaderField: "Content-Length").flatMap(Int.init),
            kind: kind
        )
    }

    private func authenticated(_ input: URLRequest) throws -> URLRequest {
        guard let token = try KeychainCredentialStore(endpoint: endpoint, service: Self.service).read()
        else { throw InstinctClientError.missingCredential }
        var request = input
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        return request
    }
}

/// The composer reacts only to an acknowledged outcome for its unchanged submission.
public enum ForegroundChatSendDecision {
    public enum Confirmation { case accepted, notSent, uncertain }
    public enum Effect: Equatable { case dismiss, restore, unchanged }

    public static func effect(confirmation: Confirmation, ownsComposer: Bool) -> Effect {
        guard ownsComposer else { return .unchanged }
        switch confirmation {
        case .accepted: return .dismiss
        case .notSent: return .restore
        case .uncertain: return .unchanged
        }
    }
}
