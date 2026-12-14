import Foundation

public struct ChatLane: Codable, Identifiable, Sendable, Equatable, Hashable {
    public let id: String
    public let name: String
    public let kind: String
    public let online: Bool

    public init(id: String, name: String, kind: String, online: Bool) {
        self.id = id
        self.name = name
        self.kind = kind
        self.online = online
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

public struct ChatTurn: Codable, Identifiable, Sendable, Equatable {
    public let id: UUID
    public let text: String
    public let reply: String?
    public let state: String
    public let lane: String?
    public let media: [ChatMedia]?
}

/// Dedicated Mac Messages origin and credential. No supervisor or model fallback.
public struct InstinctChatClient: Sendable {
    let endpoint: URL
    public var origin: String { endpoint.absoluteString }
    private static let service = "org.mairon.instinct.chat"
    private static let originKey = "instinctChatOrigin"
    static let maxLaneBytes = 128
    static let maxTextBytes = 64 * 1024
    static let maxMediaBytes = 32 * 1024 * 1024
    static let maxAttachmentIDBytes = 256
    static let maxTurnMediaCount = 32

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
        return Self(endpoint: url)
    }

    public func lanes() async throws -> [ChatLane] {
        let data = try await fetch(lanesRequest())
        return try Self.decodeLanes(data)
    }

    public func send(id: UUID, text: String, lane: String = "instinct") async throws -> ChatTurn {
        try await perform(id: id, text: text, lane: lane)
    }

    public func status(id: UUID, lane: String = "instinct") async throws -> ChatTurn {
        try await perform(id: id, text: nil, lane: lane)
    }

    public func media(lane: String, id: UUID, attachment: ChatMedia) async throws -> Data {
        let request = try mediaRequest(lane: lane, id: id, attachment: attachment)
        return try await fetchMedia(request, kind: attachment.kind)
    }

    func request(id: UUID, text: String?, lane: String = "instinct") throws -> URLRequest {
        try Self.validateLane(lane)
        if let text, text.utf8.count > Self.maxTextBytes {
            throw InstinctClientError.invalidResponse
        }
        var body = ["op": text == nil ? "status" : "send", "id": id.uuidString.lowercased()]
        body["lane"] = lane
        body["text"] = text
        return try Self.jsonRequest(url: endpoint.appending(path: "v1/chat"), body: body)
    }

    func lanesRequest() throws -> URLRequest {
        try Self.jsonRequest(url: endpoint.appending(path: "v1/chat"), body: ["op": "lanes"])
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

    private static func jsonRequest(url: URL, body: [String: String]) throws -> URLRequest {
        var req = URLRequest(url: url, timeoutInterval: 25)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(body)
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
              turn.media?.allSatisfy({ (try? Self.validate($0)) != nil }) ?? true
        else { throw InstinctClientError.invalidResponse }
        return turn
    }

    static func decodeLanes(_ data: Data) throws -> [ChatLane] {
        struct Response: Decodable { let lanes: [ChatLane] }
        let lanes = try JSONDecoder().decode(Response.self, from: data).lanes
        guard lanes.count <= 100,
              lanes.allSatisfy({ !$0.id.isEmpty && $0.id.utf8.count <= maxLaneBytes && !$0.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !$0.kind.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }),
              Set(lanes.map(\.id)).count == lanes.count
        else { throw InstinctClientError.invalidResponse }
        return lanes
    }

    private static func validateLane(_ lane: String) throws {
        guard !lane.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              lane.utf8.count <= maxLaneBytes else { throw InstinctClientError.invalidResponse }
    }

    private static func validate(_ attachment: ChatMedia) throws {
        guard !attachment.id.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              attachment.id.utf8.count <= maxAttachmentIDBytes,
              ["image", "video"].contains(attachment.kind),
              attachment.label.map({ ["before", "after"].contains($0) }) ?? true
        else { throw InstinctClientError.invalidResponse }
    }

    static func validateMediaResponse(_ data: Data, contentType: String?, contentLength: Int?, kind: String) throws -> Data {
        let normalizedType = contentType?
            .split(separator: ";", maxSplits: 1).first
            .map(String.init)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
        guard ["image", "video"].contains(kind), !data.isEmpty, data.count <= maxMediaBytes,
              contentLength.map({ $0 > 0 && $0 <= maxMediaBytes }) ?? true,
              let normalizedType,
              normalizedType.hasPrefix("\(kind)/"), normalizedType.count > kind.count + 1
        else { throw InstinctClientError.invalidResponse }
        return data
    }

    static func validateStatus(_ status: Int) throws {
        guard status == 200 else { throw InstinctClientError.server(status) }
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

    private func perform(id: UUID, text: String?, lane: String) async throws -> ChatTurn {
        let req = try request(id: id, text: text, lane: lane)
        let data = try await fetch(req)
        return try Self.decode(data, id: id, text: text, lane: lane)
    }

    func fetch(_ input: URLRequest) async throws -> Data {
        let req = try authenticated(input)
        let (data, response) = try await Self.session.data(for: req)
        guard let http = response as? HTTPURLResponse, http.url == req.url
        else { throw InstinctClientError.invalidResponse }
        try Self.validateStatus(http.statusCode)
        return data
    }

    private func fetchMedia(_ input: URLRequest, kind: String) async throws -> Data {
        let req = try authenticated(input)
        let (data, response) = try await Self.session.data(for: req)
        guard let http = response as? HTTPURLResponse, http.url == req.url
        else { throw InstinctClientError.invalidResponse }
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
