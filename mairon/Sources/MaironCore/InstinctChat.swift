import Foundation

public struct ChatLane: Codable, Identifiable, Sendable, Equatable, Hashable {
    public let id: String
    public let name: String
    public let kind: String
    public let online: Bool
    public let attachments: Bool?
    public let revision: String?

    public init(id: String, name: String, kind: String, online: Bool, attachments: Bool? = nil, revision: String? = nil) {
        self.id = id
        self.name = name
        self.kind = kind
        self.online = online
        self.attachments = attachments
        self.revision = revision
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
    static let maxUploadNameBytes = 255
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

    public func send(id: UUID, text: String, lane: String = "instinct", attachment: ChatUpload? = nil, revision: String? = nil) async throws -> ChatTurn {
        try await perform(id: id, text: text, lane: lane, attachment: attachment, revision: revision)
    }

    public func status(id: UUID, lane: String = "instinct") async throws -> ChatTurn {
        try await perform(id: id, text: nil, lane: lane)
    }

    public func media(lane: String, id: UUID, attachment: ChatMedia) async throws -> Data {
        let request = try mediaRequest(lane: lane, id: id, attachment: attachment)
        return try await fetchMedia(request, kind: attachment.kind)
    }

    func request(id: UUID, text: String?, lane: String = "instinct", attachment: ChatUpload? = nil, revision: String? = nil) throws -> URLRequest {
        try Self.validateLane(lane)
        if text == nil && attachment != nil { throw InstinctClientError.invalidResponse }
        if let text, text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, attachment == nil {
            throw InstinctClientError.invalidResponse
        }
        if let text, text.utf8.count > Self.maxTextBytes {
            throw InstinctClientError.invalidResponse
        }
        if let attachment { try Self.validate(attachment) }
        var body: [String: Any] = ["op": text == nil ? "status" : "send", "id": id.uuidString.lowercased()]
        body["lane"] = lane
        if let revision { body["revision"] = revision }
        if text == nil && lane == "instinct" { body["wait_ms"] = 6000 }
        body["text"] = text
        if let attachment {
            body["attachment"] = [
                "name": attachment.name,
                "kind": attachment.kind,
                "data": attachment.data.base64EncodedString()
            ]
        }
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

    private static func jsonRequest(url: URL, body: [String: Any]) throws -> URLRequest {
        var req = URLRequest(url: url, timeoutInterval: 25)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        guard JSONSerialization.isValidJSONObject(body) else { throw InstinctClientError.invalidResponse }
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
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
        guard status == 503 else { return try validateStatus(status) }
        struct NotSent: Decodable { let not_sent: Bool; let id: String; let lane: String }
        if let response = try? JSONDecoder().decode(NotSent.self, from: data),
           response.not_sent, UUID(uuidString: response.id) == id, response.lane == lane {
            throw InstinctClientError.notSent
        }
        throw InstinctClientError.server(503)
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

    private func perform(id: UUID, text: String?, lane: String, attachment: ChatUpload? = nil, revision: String? = nil) async throws -> ChatTurn {
        let req = try request(id: id, text: text, lane: lane, attachment: attachment, revision: revision)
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
