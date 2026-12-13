/// Local fixture transport. It never contacts Instinct or stores credentials.
public struct InstinctClient: Sendable {
    private var submitted: [String: String] = [:]
    public var submissionCount: Int { submitted.count }

    public init() {}

    /// Returns true only for a newly accepted local submission.
    @discardableResult
    public mutating func submit(id: String, text: String, connected: Bool) -> Bool {
        guard connected, !id.isEmpty, !text.isEmpty, submitted[id] == nil else { return false }
        submitted[id] = text
        return true
    }

    public func accepted(id: String, text: String) -> Bool { submitted[id] == text }
}
