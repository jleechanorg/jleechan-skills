import Foundation

public struct ChatTurn: Codable, Identifiable, Sendable, Equatable {
    public let id: UUID
    public let text: String
    public let reply: String?
    public let state: String
}

/// Dedicated Mac Messages origin and credential. No supervisor or model fallback.
public struct InstinctChatClient: Sendable {
    let endpoint: URL
    public var origin: String { endpoint.absoluteString }
    private static let service = "org.mairon.instinct.chat"
    private static let originKey = "instinctChatOrigin"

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

    public func send(id: UUID, text: String) async throws -> ChatTurn {
        try await perform(id: id, text: text)
    }

    public func status(id: UUID) async throws -> ChatTurn {
        try await perform(id: id, text: nil)
    }

    func request(id: UUID, text: String?) throws -> URLRequest {
        var body = ["op": text == nil ? "status" : "send", "id": id.uuidString.lowercased()]
        body["text"] = text
        var req = URLRequest(url: endpoint.appending(path: "v1/chat"), timeoutInterval: 25)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(body)
        return req
    }

    static func decode(_ data: Data, id: UUID, text: String?) throws -> ChatTurn {
        let turn = try JSONDecoder().decode(ChatTurn.self, from: data)
        guard turn.id == id, text == nil || text == turn.text,
              ["pending", "replied", "uncertain"].contains(turn.state),
              turn.state == "replied" ? turn.reply?.isEmpty == false : turn.reply == nil
        else { throw InstinctClientError.invalidResponse }
        return turn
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

    private func perform(id: UUID, text: String?) async throws -> ChatTurn {
        let req = try request(id: id, text: text)
        let data = try await fetch(req)
        return try Self.decode(data, id: id, text: text)
    }

    private func fetch(_ input: URLRequest) async throws -> Data {
        guard let token = try KeychainCredentialStore(endpoint: endpoint, service: Self.service).read()
        else { throw InstinctClientError.missingCredential }
        var req = input
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        let (data, response) = try await Self.session.data(for: req)
        guard let http = response as? HTTPURLResponse, http.url == req.url
        else { throw InstinctClientError.invalidResponse }
        guard http.statusCode == 200 else { throw InstinctClientError.server(http.statusCode) }
        return data
    }
}
