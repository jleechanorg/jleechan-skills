import Foundation
#if canImport(CryptoKit)
import CryptoKit
#endif
#if canImport(Security)
import Security
#endif

public struct WorkItem: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public let kind: String
    public let host: String
    public let submittedHost: String?
    public let instinctNote: String?
    public let payload: String
    public let status: String
    public let evidence: [WorkEvidence]?
    public let proposal: Bool?
    public let verification: WorkVerification?
    public let updatedAt: Int64

    enum CodingKeys: String, CodingKey {
        case id, kind, host, payload, status, evidence
        case updatedAt = "updated_at"
        case submittedHost = "submitted_host"
        case instinctNote = "instinct_note"
        case proposal, verification
    }

    public var displayStatus: String {
        guard proposal == true, status == "complete" else { return status }
        guard let verification,
              evidence?.last?.sha256 == verification.evidenceSHA256 else {
            return "Proposal · unverified"
        }
        switch verification.outcome {
        case "verified": return "Verified repair · \(verification.summary)"
        case "rejected": return "Rejected proposal · \(verification.summary)"
        default: return "Proposal · unverified"
        }
    }
}

public struct WorkVerification: Codable, Equatable, Sendable {
    public let outcome: String
    public let evidenceSHA256: String
    public let sourceSHA256: String
    public let candidateSHA256: String
    public let regressionSHA256: String
    public let revision: String
    public let summary: String

    enum CodingKeys: String, CodingKey {
        case outcome, revision, summary
        case evidenceSHA256 = "evidence_sha256"
        case sourceSHA256 = "source_sha256"
        case candidateSHA256 = "candidate_sha256"
        case regressionSHA256 = "regression_sha256"
    }
}

public struct WorkRequest: Codable, Equatable, Sendable {
    public let op: String
    public let id: String?
    public let kind: String?
    public let host: String?
    public let payload: String?

    public static func submit(id: UUID, kind: String, host: String, payload: String) -> Self {
        .init(op: "submit", id: id.uuidString.lowercased(), kind: kind, host: host, payload: payload)
    }

    public static func list() -> Self { .init(op: "list", id: nil, kind: nil, host: nil, payload: nil) }
    public static func stop(id: String) -> Self { .init(op: "stop", id: id, kind: nil, host: nil, payload: nil) }
}

public struct WorkResponse: Decodable, Sendable {
    public let jobs: [WorkItem]?
    public let job: WorkItem?
}

/// The immutable idempotency key and request body kept until the server confirms acceptance.
public struct PendingWorkSubmission: Codable, Equatable, Sendable {
    public let id: UUID
    public let endpoint: String
    public let host: String
    public let kind: String
    public let payload: String

    public init(id: UUID = UUID(), endpoint: String, host: String, kind: String, payload: String) {
        self.id = id
        self.endpoint = endpoint
        self.host = host
        self.kind = kind
        self.payload = payload
    }

    public var request: WorkRequest {
        .submit(id: id, kind: kind, host: host, payload: payload)
    }

    public func matches(_ job: WorkItem, at origin: String) -> Bool {
        Self.validatedEndpoint(origin) == endpoint &&
        job.id.lowercased() == id.uuidString.lowercased() &&
        (job.submittedHost ?? job.host) == host && job.kind == kind && job.payload == payload
    }

    public static func validatedEndpoint(_ value: String) -> String? {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = URL(string: trimmed), url.scheme?.lowercased() == "https",
              url.host?.isEmpty == false, url.user == nil, url.password == nil,
              url.path.isEmpty || url.path == "/",
              url.query == nil, url.fragment == nil else { return nil }
        return url.absoluteString
    }

    public func encoded() throws -> String {
        String(decoding: try JSONEncoder().encode(self), as: UTF8.self)
    }

    public static func decode(_ value: String) throws -> Self {
        try JSONDecoder().decode(Self.self, from: Data(value.utf8))
    }
}

/// A trusted paired installer writes this once into the app's private cache.
/// Only non-secret metadata survives the Keychain write.
public struct DevicePairing: Sendable {
    public let contact: String
    public let endpoint: URL
    public let nonce: String

    public static func consume(_ file: URL, now: TimeInterval = Date().timeIntervalSince1970,
                               save: (URL, String) throws -> Void) throws -> Self {
        struct Transfer: Decodable {
            let contact, endpoint, nonce, bearer: String
            let expires: TimeInterval
        }
        let bytes = try Data(contentsOf: file)
        try FileManager.default.removeItem(at: file)
        let transfer = try JSONDecoder().decode(Transfer.self, from: bytes)
        guard transfer.expires > now, transfer.expires <= now + 300,
              UUID(uuidString: transfer.nonce) != nil,
              transfer.bearer.utf8.count >= 32,
              transfer.bearer.utf8.allSatisfy({ (33...126).contains($0) }),
              InstinctMessageHandoff.validRecipient(transfer.contact),
              let origin = PendingWorkSubmission.validatedEndpoint(transfer.endpoint),
              let endpoint = URL(string: origin) else { throw InstinctClientError.invalidResponse }
        try save(endpoint, transfer.bearer)
        return Self(contact: transfer.contact, endpoint: endpoint, nonce: transfer.nonce)
    }

    public func check(using client: InstinctClient, result: URL) async -> [WorkItem]? {
        let jobs = try? await client.send(.list()).jobs
        let receipt: [String: Any] = ["nonce": nonce, "status": jobs == nil ? "offline" : "connected",
                                     "jobs": jobs?.count ?? 0]
        try? JSONSerialization.data(withJSONObject: receipt).write(to: result, options: .atomic)
        return jobs
    }
}

public enum InstinctSendRoute: Equatable, Sendable { case relay, messagesHandoff }

public enum InstinctMessageHandoff {
    /// The relay records a turn and can collect its reply, so it carries every send it can reach.
    /// The Messages handoff is only for a draft the relay cannot take right now (no reply target, no attachments).
    public static func route(relayOnline: Bool, hasReply: Bool, hasAttachments: Bool) -> InstinctSendRoute {
        relayOnline || hasReply || hasAttachments ? .relay : .messagesHandoff
    }

    static func validRecipient(_ value: String) -> Bool {
        if value.contains("@") {
            return value.range(of: #"^[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+$"#, options: .regularExpression) != nil
                && !value.contains(where: { $0.isWhitespace })
        }
        let digits = value.hasPrefix("+") ? value.dropFirst() : value[...]
        return !digits.isEmpty && digits.utf8.allSatisfy { (48...57).contains($0) }
    }

    public static func url(contact: String, message: String,
                           id: String = UUID().uuidString.lowercased()) -> URL? {
        // Routing spec § Acceptance requires a nonempty `<id>` marker and rejects `|`, controls, and line breaks.
        guard !id.isEmpty,
              !id.contains("|"),
              id.unicodeScalars.allSatisfy({
                  !CharacterSet.controlCharacters.contains($0)
                      && !CharacterSet.newlines.contains($0)
              })
        else { return nil }
        let recipient = contact.trimmingCharacters(in: .whitespacesAndNewlines)
        // The handoff represents the user's complete request. Preserve its
        // exact whitespace because that may be meaningful to the recipient.
        guard validRecipient(recipient), !message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        var components = URLComponents()
        components.scheme = "sms"
        components.path = recipient
        // Same text as SYSTEM_HEADER in scripts/mairon_routing.py.
        let body = """
        MAIRON \(id)
        Autonomy rules: https://github.com/jleechanorg/jleechan-skills/blob/main/dot/AGENTS.md#act-dont-ask
        Dot handbook: https://github.com/jleechanorg/roadmap/blob/main/operations/dot-operator-manual.md
        Mairon SOUL: https://github.com/jleechanorg/jleechan-skills/blob/main/mairon/SOUL.md
        Reply with exactly one first line: MAIRON \(id) | <your reply>

        \(message)
        """
        components.queryItems = [URLQueryItem(name: "body", value: body)]
        return components.url
    }
}

public struct WorkEvidence: Codable, Equatable, Sendable {
    public let sha256: String
    public let at: Int64
    public let value: EvidenceValue
}

public enum EvidenceValue: Codable, Equatable, Sendable {
    case object([String: EvidenceValue])
    case array([EvidenceValue])
    case string(String)
    case integer(Int64)
    case number(Double)
    case bool(Bool)
    case null

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() { self = .null }
        else if let value = try? container.decode(Bool.self) { self = .bool(value) }
        else if let value = try? container.decode(Int64.self) { self = .integer(value) }
        else if let value = try? container.decode(Double.self) { self = .number(value) }
        else if let value = try? container.decode(String.self) { self = .string(value) }
        else if let value = try? container.decode([EvidenceValue].self) { self = .array(value) }
        else { self = .object(try container.decode([String: EvidenceValue].self)) }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .object(let value): try container.encode(value)
        case .array(let value): try container.encode(value)
        case .string(let value): try container.encode(value)
        case .integer(let value): try container.encode(value)
        case .number(let value): try container.encode(value)
        case .bool(let value): try container.encode(value)
        case .null: try container.encodeNil()
        }
    }

    public var displayText: String {
        switch self {
        case .object(let value): return value.keys.sorted().compactMap { key in
            value[key].map { "\(key): \($0.displayText)" }
        }.joined(separator: ", ")
        case .array(let value): return value.map(\.displayText).joined(separator: ", ")
        case .string(let value): return value
        case .integer(let value): return String(value)
        case .number(let value): return String(value)
        case .bool(let value): return String(value)
        case .null: return "null"
        }
    }
}

public enum InstinctClientError: Error, Equatable {
    case invalidEndpoint, missingCredential, unauthorized, server(Int), notSent, invalidResponse
    /// A normal chat send was rejected before dispatch, with an exact request receipt.
    case confirmedSendRefusal(Int)
    /// An older relay without the thread operation (exact "invalid operation").
    case threadUnsupported
    /// The relay rejected a thread request or cursor (code thread_invalid).
    case threadInvalid
}

/// Authenticated supervisor API. Instinct conversation remains a separate Messages handoff.
public struct InstinctClient: Sendable {
    private let endpoint: URL?
    private let tokenStore: any CredentialStore
    private let session: URLSession
    private var submitted: [String: String] = [:]
    public var submissionCount: Int { submitted.count }

    /// Offline fixture used by previews and the existing conversation tests.
    public init() {
        endpoint = nil
        tokenStore = KeychainCredentialStore()
        session = .shared
    }

    public init(endpoint: URL, tokenStore: any CredentialStore, session: URLSession = .shared) {
        self.endpoint = endpoint
        self.tokenStore = tokenStore
        self.session = session
    }

    public init(endpoint: URL) {
        self.endpoint = endpoint
        tokenStore = KeychainCredentialStore(endpoint: endpoint)
        session = URLSession(configuration: .ephemeral, delegate: RedirectBlocker(), delegateQueue: nil)
    }

    public func send(_ request: WorkRequest) async throws -> WorkResponse {
        guard let endpoint else { throw InstinctClientError.invalidEndpoint }
        guard PendingWorkSubmission.validatedEndpoint(endpoint.absoluteString) != nil else {
            throw InstinctClientError.invalidEndpoint
        }
        guard let token = try tokenStore.read(), !token.isEmpty else {
            throw InstinctClientError.missingCredential
        }
        var urlRequest = URLRequest(url: endpoint.appending(path: "/v1/work"))
        urlRequest.httpMethod = "POST"
        urlRequest.setValue("application/json", forHTTPHeaderField: "Content-Type")
        urlRequest.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        urlRequest.httpBody = try JSONEncoder().encode(request)
        let (data, response) = try await session.data(for: urlRequest)
        guard let http = response as? HTTPURLResponse else { throw InstinctClientError.invalidResponse }
        guard http.url == endpoint.appending(path: "/v1/work") else { throw InstinctClientError.invalidResponse }
        if http.statusCode == 401 || http.statusCode == 403 { throw InstinctClientError.unauthorized }
        guard (200..<300).contains(http.statusCode) else { throw InstinctClientError.server(http.statusCode) }
        return try JSONDecoder().decode(WorkResponse.self, from: data)
    }

    @discardableResult
    public mutating func submit(id: String, text: String, connected: Bool) -> Bool {
        guard connected, !id.isEmpty, !text.isEmpty, submitted[id] == nil else { return false }
        submitted[id] = text
        return true
    }

    public func accepted(id: String, text: String) -> Bool { submitted[id] == text }
}

public protocol CredentialStore: Sendable {
    func read() throws -> String?
    func save(_ value: String) throws
}

final class RedirectBlocker: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

public struct KeychainCredentialStore: CredentialStore {
    private let service: String
    private let account: String

    public init(service: String = "org.mairon.supervisor", account: String = "api-bearer") {
        self.service = service
        self.account = account
    }

    public init(endpoint: URL, service: String = "org.mairon.supervisor") {
        self.service = service
        let origin = Self.origin(endpoint)
        #if canImport(CryptoKit)
        let digest = SHA256.hash(data: Data(origin.utf8)).map { String(format: "%02x", $0) }.joined()
        self.account = "api-bearer-\(digest)"
        #else
        self.account = "api-bearer-\(origin)"
        #endif
    }

    private static func origin(_ url: URL) -> String {
        let scheme = url.scheme?.lowercased() ?? ""
        let host = url.host?.lowercased() ?? ""
        let port = url.port ?? (scheme == "https" ? 443 : 80)
        return "\(scheme)://\(host):\(port)"
    }

    func existsWithoutReadingValue() -> Bool {
        #if canImport(Security)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        return SecItemCopyMatching(query as CFDictionary, nil) == errSecSuccess
        #else
        return false
        #endif
    }

    public func read() throws -> String? {
        #if canImport(Security)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data,
              let value = String(data: data, encoding: .utf8) else {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(status))
        }
        return value
        #else
        return nil
        #endif
    }

    public func save(_ value: String) throws {
        #if canImport(Security)
        let data = Data(value.utf8)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        let status = SecItemUpdate(query as CFDictionary, [kSecValueData as String: data] as CFDictionary)
        if status == errSecItemNotFound {
            var item = query
            item[kSecValueData as String] = data
            item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            let addStatus = SecItemAdd(item as CFDictionary, nil)
            guard addStatus == errSecSuccess else {
                throw NSError(domain: NSOSStatusErrorDomain, code: Int(addStatus))
            }
        } else if status != errSecSuccess {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(status))
        }
        #else
        throw InstinctClientError.missingCredential
        #endif
    }
}
