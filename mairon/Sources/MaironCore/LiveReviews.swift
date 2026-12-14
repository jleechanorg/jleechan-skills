import Foundation

public struct ReviewMedia: Decodable, Sendable {
    public let lane: String
    public let turnID: UUID
    public let attachments: [ChatMedia]
}

public struct LiveCard: Decodable, Identifiable, Sendable {
    public let repository, title, head, url, workflow: String
    public let number: Int
    public let decisions: Bool
    public let needsDecision: Bool
    public let decision: String?
    public let evidence: [String]
    public let media: [ReviewMedia]?
    public var id: String { "\(repository)#\(number)@\(head)" }
    public var pullRequest: URL? {
        guard url == "https://github.com/\(repository)/pull/\(number)",
              repository.range(of: #"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$"#, options: .regularExpression) != nil
        else { return nil }
        return URL(string: url)
    }

    private enum CodingKeys: String, CodingKey {
        case repository, title, head, url, workflow, number, decisions, needsDecision
        case decision, evidence, media
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        repository = try values.decode(String.self, forKey: .repository)
        title = try values.decode(String.self, forKey: .title)
        head = try values.decode(String.self, forKey: .head)
        url = try values.decode(String.self, forKey: .url)
        workflow = try values.decode(String.self, forKey: .workflow)
        number = try values.decode(Int.self, forKey: .number)
        decisions = try values.decode(Bool.self, forKey: .decisions)
        needsDecision = try values.decodeIfPresent(Bool.self, forKey: .needsDecision) ?? false
        decision = try values.decodeIfPresent(String.self, forKey: .decision)
        evidence = try values.decode([String].self, forKey: .evidence)
        media = try values.decodeIfPresent([ReviewMedia].self, forKey: .media)
    }
}

public struct RecordedReview: Decodable, Sendable {
    public let repository, head, action: String
    public let number, at: Int
}

public struct ReviewSnapshot: Decodable, Sendable {
    public let cards: [LiveCard]
    public let history: [RecordedReview]
    public let errors: [String]
}

extension InstinctChatClient {
    private func reviewRequest(_ fields: [String: Any]) throws -> URLRequest {
        var request = URLRequest(url: endpoint.appending(path: "v1/chat"), timeoutInterval: 45)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: fields)
        return request
    }

    public func reviews() async throws -> ReviewSnapshot {
        let data = try await fetch(reviewRequest(["op": "reviews"]))
        return try JSONDecoder().decode(ReviewSnapshot.self, from: data)
    }

    func decisionRequest(_ action: DecisionAction, card: LiveCard) throws -> URLRequest {
        guard card.decisions, card.pullRequest != nil, card.number > 0,
              card.head.range(of: #"^[a-fA-F0-9]{40}([a-fA-F0-9]{24})?$"#, options: .regularExpression) != nil
        else { throw InstinctClientError.invalidResponse }
        return try reviewRequest(["op": "decide", "repository": card.repository,
                                  "number": card.number, "head": card.head, "workflow": card.workflow, "action": action.rawValue])
    }

    static func recordedDecision(_ data: Data) throws -> DecisionAction? {
        struct Receipt: Decodable {
            let ok: Bool
            let already_recorded: Bool?
            let decision: DecisionAction?
        }
        let receipt = try JSONDecoder().decode(Receipt.self, from: data)
        guard receipt.ok else { throw InstinctClientError.invalidResponse }
        guard receipt.already_recorded == true else { return nil }
        guard let action = receipt.decision else { throw InstinctClientError.invalidResponse }
        return action
    }

    public func decide(_ action: DecisionAction, card: LiveCard) async throws -> DecisionAction? {
        let data = try await fetch(decisionRequest(action, card: card))
        return try Self.recordedDecision(data)
    }
}
