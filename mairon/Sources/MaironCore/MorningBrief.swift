import Foundation

/// Whether a brief section can be treated as a current view of its source.
public enum MorningBriefSourceState: Equatable, Sendable {
    case loading
    case refreshing
    case current
    case stale
    case unavailable
}

public enum MorningBriefSectionState: Equatable, Sendable {
    case loading
    case refreshing
    case current
    case stale
    case unavailable
    case empty
}

public enum MorningBriefRowKind: Equatable, Sendable {
    case needsDecision
    case completedWork
    case recordedDecision
}

public struct MorningBriefRow: Equatable, Identifiable, Sendable {
    public let id: String
    public let kind: MorningBriefRowKind
    public let title: String
    public let detail: String
    public let timestamp: Int64
    /// This describes the local evidence record. It does not certify external outcomes.
    public let evidenceNote: String?

    public init(id: String, kind: MorningBriefRowKind, title: String, detail: String,
                timestamp: Int64, evidenceNote: String? = nil) {
        self.id = id
        self.kind = kind
        self.title = title
        self.detail = detail
        self.timestamp = timestamp
        self.evidenceNote = evidenceNote
    }
}

public struct MorningBriefSection: Equatable, Sendable {
    public let state: MorningBriefSectionState
    public let rows: [MorningBriefRow]
    public let additionalCount: Int

    public init(state: MorningBriefSectionState, rows: [MorningBriefRow], additionalCount: Int = 0) {
        self.state = state
        self.rows = rows
        self.additionalCount = additionalCount
    }
}

/// A small, source-aware view of the three streams used by Catch up.
/// Only supervisor jobs, current explicit human decision requests and locally
/// recorded review decisions enter the brief. It makes no fleet-wide claims.
public struct MorningBrief: Equatable, Sendable {
    public let needsYou: MorningBriefSection
    public let completedWork: MorningBriefSection
    public let decisionsMade: MorningBriefSection

    public init(needsYou: MorningBriefSection, completedWork: MorningBriefSection,
                decisionsMade: MorningBriefSection) {
        self.needsYou = needsYou
        self.completedWork = completedWork
        self.decisionsMade = decisionsMade
    }

    public static func build(
        jobs: [WorkItem],
        cards: [LiveCard],
        history: [RecordedReview],
        workState: MorningBriefSourceState,
        reviewState: MorningBriefSourceState,
        workSince: Int64,
        decisionsSince: Int64,
        limit: Int = 5
    ) -> Self {
        let maximum = max(0, limit)
        let requests = cards
            .filter { $0.needsDecision && $0.decisions && $0.decision == nil }
            .sorted { ($0.repository, $0.number, $0.head) < ($1.repository, $1.number, $1.head) }
            .map { card in
                MorningBriefRow(
                    id: card.id,
                    kind: .needsDecision,
                    title: card.title,
                    detail: "\(card.repository) #\(card.number) · revision \(card.head)",
                    timestamp: 0,
                    evidenceNote: "Explicit decision request on the displayed revision"
                )
            }

        let completed = jobs
            .filter { $0.status == "complete" && $0.updatedAt > workSince }
            .sorted { $0.updatedAt > $1.updatedAt }
            .map { job in
                let evidenceCount = job.evidence?.count ?? 0
                let evidenceNote: String
                if job.displayStatus.hasPrefix("Verified repair") {
                    evidenceNote = "Supervisor proposal has matching local verification evidence"
                } else if evidenceCount > 0 {
                    evidenceNote = "Supervisor reported completion; \(evidenceCount) evidence record(s) available"
                } else {
                    evidenceNote = "Supervisor reported completion; no evidence records were supplied"
                }
                return MorningBriefRow(
                    id: job.id,
                    kind: .completedWork,
                    title: job.payload,
                    detail: "\(job.host.capitalized) · \(job.kind.capitalized) · \(job.displayStatus)",
                    timestamp: job.updatedAt,
                    evidenceNote: evidenceNote
                )
            }

        let decisions = history
            .filter { Int64($0.at) > decisionsSince }
            .sorted { $0.at > $1.at }
            .map { record in
                MorningBriefRow(
                    id: "\(record.repository)#\(record.number)@\(record.head)#\(record.at)",
                    kind: .recordedDecision,
                    title: record.action == "approve" ? "Approval recorded" : "Changes requested",
                    detail: "\(record.repository) #\(record.number) · revision \(record.head)",
                    timestamp: Int64(record.at),
                    evidenceNote: "Decision record stored on the paired Mac; GitHub outcome is not implied"
                )
            }

        return Self(
            needsYou: section(rows: requests, source: reviewState, limit: maximum),
            completedWork: section(rows: completed, source: workState, limit: maximum),
            decisionsMade: section(rows: decisions, source: reviewState, limit: maximum)
        )
    }

    private static func section(rows: [MorningBriefRow], source: MorningBriefSourceState,
                                limit: Int) -> MorningBriefSection {
        let state: MorningBriefSectionState
        switch source {
        case .loading: state = .loading
        case .refreshing: state = .refreshing
        case .stale: state = .stale
        case .unavailable: state = .unavailable
        case .current: state = rows.isEmpty ? .empty : .current
        }
        return MorningBriefSection(state: state, rows: Array(rows.prefix(limit)),
                                   additionalCount: max(0, rows.count - limit))
    }
}
