import Foundation
#if canImport(Security) && canImport(CryptoKit)
import Security
import CryptoKit
#endif

public enum DeviceThreadError: Error, Equatable {
    case invalidEnrollment, invalidRequest, invalidResponse, staleSession, rejected(Int)
}

/// Minted from provisioned enrollment, never by decoding a data response.
public struct DeviceThreadSessionIdentity: Equatable, Sendable {
    public let id: UUID
    public let binding: String
    public let epoch: String

    // Internal so cross-language fixtures can exercise the real decoder without a live provider.
    init(binding: String, epoch: String) throws {
        guard binding.utf8.count == 64, binding.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
              !epoch.isEmpty, epoch.utf8.count <= InstinctChatClient.maxThreadGUIDBytes,
              !epoch.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
        else { throw DeviceThreadError.invalidEnrollment }
        self.id = UUID()
        self.binding = binding
        self.epoch = epoch
    }
}

public struct AuthenticatedThreadRequest: Sendable {
    public let session: DeviceThreadSessionIdentity
    public let kind: ThreadPageKind
    public let after: String?
    public let before: String?
    public let limit: Int
    let generation: UInt64

    init(_ request: ThreadRequest, session: DeviceThreadSessionIdentity, generation: UInt64) throws {
        guard (1...ThreadStore.catchUpLimit).contains(request.limit),
              request.after.map(DeviceThreadCodec.validCursor) ?? true,
              request.before.map(DeviceThreadCodec.validCursor) ?? true else { throw DeviceThreadError.invalidRequest }
        switch request.kind {
        case .newest, .anchor:
            guard request.after == nil, request.before == nil else { throw DeviceThreadError.invalidRequest }
        case .after:
            guard request.after != nil, request.before == nil else { throw DeviceThreadError.invalidRequest }
        case .before:
            guard request.before != nil, request.after == nil else { throw DeviceThreadError.invalidRequest }
        }
        self.session = session
        self.kind = request.kind
        self.after = request.after
        self.before = request.before
        self.limit = request.limit
        self.generation = generation
    }
}

/// Opaque to callers; not Decodable and cannot be made from an ordinary ThreadPage.
public struct AuthenticatedThreadPage: Sendable {
    public let request: AuthenticatedThreadRequest
    public var isEmpty: Bool { page.items.isEmpty }
    public var hasMore: Bool { page.hasMore }
    let page: ThreadPage

    fileprivate init(request: AuthenticatedThreadRequest, page: ThreadPage) {
        self.request = request
        self.page = page
    }
}

enum DeviceThreadCodec {
    static let contract = "device-placeholder-withdrawal-v1"
    static let maxBytes = 4 * 1024 * 1024
    private static let maxProofPairs = 2048

    static func validCursor(_ value: String) -> Bool {
        (1...2048).contains(value.utf8.count) && value.utf8.allSatisfy {
            (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 45 || $0 == 95
        }
    }

    private struct Cursor: Codable {
        let after: String?
        let before: String?
        let limit: Int
        enum CodingKeys: String, CodingKey { case after, before, limit }

        init(_ request: AuthenticatedThreadRequest) {
            after = request.after; before = request.before; limit = request.limit
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            guard c.contains(.after), c.contains(.before) else { throw DeviceThreadError.invalidResponse }
            after = try c.decodeIfPresent(String.self, forKey: .after)
            before = try c.decodeIfPresent(String.self, forKey: .before)
            limit = try c.decode(Int.self, forKey: .limit)
        }
        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: CodingKeys.self)
            try c.encode(after, forKey: .after); try c.encode(before, forKey: .before)
            try c.encode(limit, forKey: .limit)
        }
    }

    private struct Body: Encodable {
        let request: AuthenticatedThreadRequest
        enum CodingKeys: String, CodingKey { case contract, after, before, limit }
        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: CodingKeys.self)
            try c.encode(DeviceThreadCodec.contract, forKey: .contract)
            try c.encode(request.after, forKey: .after); try c.encode(request.before, forKey: .before)
            try c.encode(request.limit, forKey: .limit)
        }
    }

    private struct Pair: Decodable, Hashable {
        let guid: String
        let incarnation: String
        var valid: Bool {
            guard guid.hasPrefix(ThreadStore.placeholderPrefix) else { return false }
            let turn = String(guid.dropFirst(ThreadStore.placeholderPrefix.count))
            return UUID(uuidString: turn)?.uuidString.lowercased() == turn
                && UUID(uuidString: incarnation)?.uuidString.lowercased() == incarnation
        }
        var value: PlaceholderIncarnation { PlaceholderIncarnation(guid: guid, incarnation: incarnation) }
    }
    private struct Proof: Decodable {
        let issued: [Pair]
        let withdrawn: [Pair]
        var valid: Bool {
            issued.count <= DeviceThreadCodec.maxProofPairs && withdrawn.count <= DeviceThreadCodec.maxProofPairs
                && issued.allSatisfy(\.valid) && withdrawn.allSatisfy(\.valid)
                && Set(issued.map(\.guid)).count == issued.count && Set(withdrawn).count == withdrawn.count
                && Set(issued).isDisjoint(with: withdrawn)
        }
    }
    private struct Rows: Decodable {
        let page: ThreadPage
        let proof: Proof?
        enum CodingKeys: String, CodingKey {
            case proof = "placeholder_proof", next = "next_after", previous = "prev_before"
            case stale, reset, hasEarlier = "has_earlier", hasMore = "has_more"
        }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            guard c.contains(.next), c.contains(.previous) else { throw DeviceThreadError.invalidResponse }
            for key in [CodingKeys.stale, .reset, .hasEarlier, .hasMore] { _ = try c.decode(Bool.self, forKey: key) }
            // A verified proof is a value. Explicit null is not a negotiated proof.
            proof = c.contains(.proof) ? try c.decode(Proof.self, forKey: .proof) : nil
            page = try ThreadPage(from: decoder)
        }
    }
    private struct Envelope: Decodable {
        let contract: String
        let scope: String
        let epoch: String
        let request: Cursor
        let page: Rows
    }

    static func encode(_ request: AuthenticatedThreadRequest) throws -> Data {
        try JSONEncoder().encode(Body(request: request))
    }

    // Internal for fixtures. Production calls only after the dedicated mTLS request succeeds.
    static func decode(_ data: Data, matching request: AuthenticatedThreadRequest) throws -> AuthenticatedThreadPage {
        guard data.count <= maxBytes else { throw DeviceThreadError.invalidResponse }
        let envelope = try JSONDecoder().decode(Envelope.self, from: data)
        let rows = envelope.page.page
        guard envelope.contract == contract,
              envelope.scope == request.session.binding,
              envelope.epoch == request.session.epoch, rows.epoch == request.session.epoch,
              envelope.request.after == request.after, envelope.request.before == request.before,
              envelope.request.limit == request.limit,
              rows.items.count <= InstinctChatClient.maxThreadPageItems,
              Set(rows.items.map(\.guid)).count == rows.items.count,
              rows.items.allSatisfy(InstinctChatClient.isValidThreadItem),
              rows.nextAfter.map(validCursor) ?? true, rows.prevBefore.map(validCursor) ?? true,
              !rows.hasMore || rows.nextAfter != nil
        else { throw DeviceThreadError.invalidResponse }
        var proof: PlaceholderProof?
        if let candidate = envelope.page.proof {
            guard candidate.valid, !rows.stale, !rows.reset, request.kind != .before
            else { throw DeviceThreadError.invalidResponse }
            if request.kind != .anchor {
                proof = PlaceholderProof(scope: request.session.storeScope, epoch: rows.epoch,
                                         issued: candidate.issued.map(\.value), withdrawn: candidate.withdrawn.map(\.value))
            }
        }
        let page = ThreadPage(items: rows.items, nextAfter: rows.nextAfter, prevBefore: rows.prevBefore,
                              hasEarlier: rows.hasEarlier, hasMore: rows.hasMore, stale: rows.stale, reset: rows.reset,
                              epoch: rows.epoch, appReplyLinks: nil, placeholderProof: proof)
        return AuthenticatedThreadPage(request: request, page: page)
    }
}

extension DeviceThreadSessionIdentity {
    // Internal adapter to the prototype's typed proof scope. Neither string is a user identifier.
    var storeScope: ThreadScope { ThreadScope(account: binding, conversation: epoch) }
}

#if canImport(Security) && canImport(CryptoKit)
public final class DeviceThreadTransport: @unchecked Sendable {
    public let identity: DeviceThreadSessionIdentity
    private let url: URL
    private let serverCertificateSHA256: String
    private let clientIdentity: SecIdentity

    /// All identity and pin inputs come from verified enrollment. Never learn them from a data page.
    public init(endpoint: URL, serverCertificateSHA256: String, clientIdentity: SecIdentity,
                binding: String, epoch: String) throws {
        guard var parts = URLComponents(url: endpoint, resolvingAgainstBaseURL: false),
              parts.scheme == "https", let host = parts.host, !host.isEmpty,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/",
              serverCertificateSHA256.utf8.count == 64,
              serverCertificateSHA256.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) })
        else { throw DeviceThreadError.invalidEnrollment }
        parts.path = "/v1/device-thread"
        guard let url = parts.url else { throw DeviceThreadError.invalidEnrollment }
        self.identity = try DeviceThreadSessionIdentity(binding: binding, epoch: epoch)
        self.url = url
        self.serverCertificateSHA256 = serverCertificateSHA256
        self.clientIdentity = clientIdentity
    }

    public func fetch(_ request: AuthenticatedThreadRequest) async throws -> AuthenticatedThreadPage {
        guard request.session == identity else { throw DeviceThreadError.staleSession }
        var outgoing = URLRequest(url: url, timeoutInterval: 20)
        outgoing.httpMethod = "POST"
        outgoing.setValue("application/json", forHTTPHeaderField: "Content-Type")
        outgoing.httpBody = try DeviceThreadCodec.encode(request)
        let policy = DeviceTLSChallenge(url: url, pin: serverCertificateSHA256, identity: clientIdentity)
        let config = URLSessionConfiguration.ephemeral
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.urlCache = nil
        config.timeoutIntervalForResource = 30
        // One request per session: no reuse of a connection's authentication state across requests.
        let session = URLSession(configuration: config, delegate: policy, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        let (stream, received) = try await session.bytes(for: outgoing)
        guard policy.verified(), let response = received as? HTTPURLResponse, response.url == url
        else { throw DeviceThreadError.invalidResponse }
        guard response.statusCode == 200 else { throw DeviceThreadError.rejected(response.statusCode) }
        guard response.mimeType == "application/json", response.expectedContentLength <= Int64(DeviceThreadCodec.maxBytes)
        else { throw DeviceThreadError.invalidResponse }
        var data = Data()
        for try await byte in stream {
            guard data.count < DeviceThreadCodec.maxBytes else { throw DeviceThreadError.invalidResponse }
            data.append(byte)
        }
        return try DeviceThreadCodec.decode(data, matching: request)
    }
}

private final class DeviceTLSChallenge: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    private let url: URL
    private let pin: String
    private let identity: SecIdentity
    private let lock = NSLock()
    private var checkedServer = false
    private var furnishedCertificate = false

    init(url: URL, pin: String, identity: SecIdentity) {
        self.url = url; self.pin = pin; self.identity = identity
    }

    func verified() -> Bool {
        lock.lock(); defer { lock.unlock() }
        return checkedServer && furnishedCertificate
    }

    private func handle(_ challenge: URLAuthenticationChallenge,
                        _ completion: (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let target = challenge.protectionSpace
        guard target.host.lowercased() == url.host?.lowercased(), target.port == (url.port ?? 443),
              challenge.previousFailureCount == 0
        else { return completion(.cancelAuthenticationChallenge, nil) }
        switch target.authenticationMethod {
        case NSURLAuthenticationMethodServerTrust:
            guard let trust = target.serverTrust, SecTrustEvaluateWithError(trust, nil),
                  let certificates = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
                  let leaf = certificates.first else { return completion(.cancelAuthenticationChallenge, nil) }
            let actual = SHA256.hash(data: SecCertificateCopyData(leaf) as Data).map { String(format: "%02x", $0) }.joined()
            guard actual == pin else { return completion(.cancelAuthenticationChallenge, nil) }
            lock.lock(); checkedServer = true; lock.unlock()
            completion(.useCredential, URLCredential(trust: trust))
        case NSURLAuthenticationMethodClientCertificate:
            lock.lock(); let serverVerified = checkedServer; lock.unlock()
            guard serverVerified else { return completion(.cancelAuthenticationChallenge, nil) }
            lock.lock(); furnishedCertificate = true; lock.unlock()
            completion(.useCredential, URLCredential(identity: identity, certificates: nil, persistence: .forSession))
        default:
            completion(.cancelAuthenticationChallenge, nil)
        }
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        handle(challenge, completionHandler)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        handle(challenge, completionHandler)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
#endif
