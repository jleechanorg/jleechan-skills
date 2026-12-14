import Foundation
import XCTest
@testable import MaironCore

final class MorningBriefTests: XCTestCase {
    func testCurrentBriefIncludesOnlyExplicitRequestsCompletedWorkAndLocalDecisions() throws {
        let current = String(repeating: "a", count: 40)
        let request = try card(title: "Needs a decision", number: 1, head: current, needs: true)
        let routine = try card(title: "Routine review", number: 2, head: current, needs: false)
        let resolved = try card(title: "Already resolved", number: 3, head: current,
                                needs: true, decision: "approve")
        let brief = MorningBrief.build(
            jobs: [try job(id: "complete-new", status: "complete", updatedAt: 101),
                   try job(id: "complete-old", status: "complete", updatedAt: 90),
                   try job(id: "running", status: "running", updatedAt: 102)],
            cards: [routine, request, resolved],
            history: [RecordedReview(repository: "owner/repo", head: current, action: "approve",
                                     number: 8, at: 105),
                     RecordedReview(repository: "owner/repo", head: current, action: "request_changes",
                                     number: 7, at: 95)],
            workState: .current,
            reviewState: .current,
            workSince: 100,
            decisionsSince: 90,
            limit: 5
        )

        XCTAssertEqual(brief.needsYou.state, .current)
        XCTAssertEqual(brief.needsYou.rows.map(\.title), ["Needs a decision"])
        XCTAssertEqual(brief.completedWork.state, .current)
        XCTAssertEqual(brief.completedWork.rows.map(\.id), ["complete-new"])
        XCTAssertTrue(try XCTUnwrap(brief.completedWork.rows.first).evidenceNote?.contains("no evidence") == true)
        XCTAssertEqual(brief.decisionsMade.state, .current)
        XCTAssertEqual(brief.decisionsMade.rows.first?.title, "Approval recorded")
        XCTAssertEqual(brief.decisionsMade.rows.count, 2,
                       "review decisions use their own history rather than the supervisor work cursor")
        XCTAssertTrue(brief.decisionsMade.rows[0].evidenceNote?.contains("not implied") == true)
    }

    func testLastConfirmedDataIsMarkedStaleAndNotChangedIntoAnEmptyResult() throws {
        let current = String(repeating: "b", count: 40)
        let brief = MorningBrief.build(
            jobs: [try job(id: "last-known", status: "complete", updatedAt: 120)],
            cards: [try card(title: "Last known request", number: 4, head: current, needs: true)],
            history: [],
            workState: .stale,
            reviewState: .stale,
            workSince: 100,
            decisionsSince: 0
        )
        XCTAssertEqual(brief.needsYou.state, .stale)
        XCTAssertEqual(brief.needsYou.rows.first?.title, "Last known request")
        XCTAssertEqual(brief.completedWork.state, .stale)
        XCTAssertEqual(brief.completedWork.rows.first?.id, "last-known")
        XCTAssertEqual(brief.decisionsMade.state, .stale)
        XCTAssertTrue(brief.decisionsMade.rows.isEmpty)
    }

    func testLoadingUnavailableAndVerifiedEmptyRemainDistinct() {
        let emptyLoading = MorningBrief.build(jobs: [], cards: [], history: [],
                                             workState: .loading, reviewState: .loading,
                                             workSince: 0, decisionsSince: 0)
        XCTAssertEqual(emptyLoading.needsYou.state, .loading)
        XCTAssertEqual(emptyLoading.completedWork.state, .loading)

        let emptyCurrent = MorningBrief.build(jobs: [], cards: [], history: [],
                                              workState: .current, reviewState: .current,
                                              workSince: 0, decisionsSince: 0)
        XCTAssertEqual(emptyCurrent.needsYou.state, .empty)
        XCTAssertEqual(emptyCurrent.completedWork.state, .empty)
        XCTAssertEqual(emptyCurrent.decisionsMade.state, .empty)

        let unavailable = MorningBrief.build(jobs: [], cards: [], history: [],
                                             workState: .unavailable, reviewState: .unavailable,
                                             workSince: 0, decisionsSince: 0)
        XCTAssertEqual(unavailable.needsYou.state, .unavailable)
        XCTAssertEqual(unavailable.completedWork.state, .unavailable)
        XCTAssertEqual(unavailable.decisionsMade.state, .unavailable)
    }

    func testSectionsCapRowsAndReportAdditionalCount() throws {
        let jobs = try (1...7).map { try job(id: "job-\($0)", status: "complete", updatedAt: Int64(100 + $0)) }
        let brief = MorningBrief.build(jobs: jobs, cards: [], history: [],
                                       workState: .current, reviewState: .current,
                                       workSince: 0, decisionsSince: 0, limit: 3)
        XCTAssertEqual(brief.completedWork.rows.count, 3)
        XCTAssertEqual(brief.completedWork.additionalCount, 4)
        XCTAssertEqual(brief.completedWork.rows.map(\.timestamp), [107, 106, 105])
    }

    func testIndependentReadCursorsDoNotHideOtherOriginOrOpenRequests() throws {
        let head = String(repeating: "c", count: 40)
        let pending = try card(title: "Still needs you", number: 12, head: head, needs: true)
        let brief = MorningBrief.build(
            jobs: [try job(id: "other-origin-work", status: "complete", updatedAt: 101)],
            cards: [pending],
            history: [RecordedReview(repository: "owner/repo", head: head, action: "approve",
                                     number: 11, at: 102)],
            workState: .current,
            reviewState: .current,
            workSince: 102,
            decisionsSince: 103
        )
        XCTAssertTrue(brief.completedWork.rows.isEmpty)
        XCTAssertTrue(brief.decisionsMade.rows.isEmpty)
        XCTAssertEqual(brief.needsYou.rows.map(\.id), [pending.id],
                       "read cursors only mark completed records and decisions already made")
    }

    func testWorkAndReviewAcknowledgementsUseIndependentCursors() throws {
        let head = String(repeating: "d", count: 40)
        let job = try job(id: "completed", status: "complete", updatedAt: 150)
        let decision = RecordedReview(repository: "owner/repo", head: head,
                                      action: "approve", number: 14, at: 150)
        let request = try card(title: "Unanswered", number: 15, head: head, needs: true)

        let workRead = MorningBrief.build(
            jobs: [job], cards: [request], history: [decision],
            workState: .current, reviewState: .current,
            workSince: 150, decisionsSince: 0
        )
        XCTAssertTrue(workRead.completedWork.rows.isEmpty)
        XCTAssertEqual(workRead.decisionsMade.rows.count, 1)
        XCTAssertEqual(workRead.needsYou.rows.map(\.id), [request.id])

        let decisionRead = MorningBrief.build(
            jobs: [job], cards: [request], history: [decision],
            workState: .current, reviewState: .current,
            workSince: 0, decisionsSince: 150
        )
        XCTAssertEqual(decisionRead.completedWork.rows.map(\.id), [job.id])
        XCTAssertTrue(decisionRead.decisionsMade.rows.isEmpty)
        XCTAssertEqual(decisionRead.needsYou.rows.map(\.id), [request.id],
                       "acknowledging completed work or prior decisions never hides an unanswered request")
    }

    private func card(title: String, number: Int, head: String, needs: Bool,
                      decision: String? = nil) throws -> LiveCard {
        var value: [String: Any] = [
            "title": title, "repository": "owner/repo", "number": number,
            "head": head, "url": "https://github.com/owner/repo/pull/\(number)",
            "workflow": "review", "evidence": [], "decisions": true,
            "needsDecision": needs
        ]
        value["decision"] = decision
        return try JSONDecoder().decode(LiveCard.self, from: JSONSerialization.data(withJSONObject: value))
    }

    private func job(id: String, status: String, updatedAt: Int64) throws -> WorkItem {
        let value: [String: Any] = [
            "id": id, "kind": "check", "host": "linux", "payload": "Synthetic task \(id)",
            "status": status, "updated_at": updatedAt
        ]
        return try JSONDecoder().decode(WorkItem.self, from: JSONSerialization.data(withJSONObject: value))
    }
}
