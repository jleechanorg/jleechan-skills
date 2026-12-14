import Foundation

public struct PullRequestID: Hashable, Codable, Sendable {
    public let repository: String
    public let number: Int

    public init(repository: String, number: Int) {
        self.repository = repository
        self.number = number
    }
}

public struct ReviewCard: Identifiable, Equatable, Sendable {
    public let id: PullRequestID
    public let title: String
    public let head: String

    public init(id: PullRequestID, title: String, head: String) {
        self.id = id
        self.title = title
        self.head = head
    }
}

public enum DecisionAction: String, CaseIterable, Codable, Sendable {
    case approve
    case requestChanges = "request changes"
}

public enum DecisionInput: Equatable, Sendable {
    case tap(DecisionAction)
    case typed(String)

    fileprivate var action: DecisionAction? {
        switch self {
        case let .tap(action):
            return action
        case let .typed(text):
            return DecisionAction(rawValue: text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
        }
    }
}

public enum DecisionError: Error, Equatable, Sendable {
    case missingCard
    case staleCard
    case unsupportedInput
}

/// A local review record, not merge authority or a remote action receipt.
public struct ReviewDecision: Identifiable, Equatable, Codable, Sendable {
    public let id: UUID
    public let pullRequest: PullRequestID
    public let head: String
    public let action: DecisionAction
}

/// An in-memory fixture adapter. It has no credentials, network or merge executor.
public struct ReviewQueue: Sendable {
    public private(set) var cards: [ReviewCard]
    public private(set) var decisions: [ReviewDecision]

    public init(cards: [ReviewCard], decisions: [ReviewDecision] = []) {
        self.cards = cards
        self.decisions = decisions
    }

    public mutating func replaceCards(_ cards: [ReviewCard]) {
        self.cards = cards
    }

    @discardableResult
    public mutating func record(_ input: DecisionInput, for displayed: ReviewCard) throws -> ReviewDecision {
        guard let current = cards.first(where: { $0.id == displayed.id }) else {
            throw DecisionError.missingCard
        }
        guard current.head == displayed.head else { throw DecisionError.staleCard }
        guard let action = input.action else { throw DecisionError.unsupportedInput }
        let decision = ReviewDecision(
            id: UUID(), pullRequest: displayed.id, head: displayed.head, action: action
        )
        decisions.append(decision)
        return decision
    }
}

/// Device-local fixture storage, separate from any authenticated work ledger.
public struct ReviewHistoryFile: Sendable {
    private let url: URL

    public init(url: URL) { self.url = url }

    public func load() throws -> [ReviewDecision] {
        do {
            return try JSONDecoder().decode([ReviewDecision].self, from: Data(contentsOf: url))
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile {
            return []
        }
    }

    public func save(_ decisions: [ReviewDecision]) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                withIntermediateDirectories: true)
        try JSONEncoder().encode(decisions).write(to: url, options: .atomic)
    }
}
