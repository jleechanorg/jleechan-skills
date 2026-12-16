import Foundation
import XCTest
@testable import MaironCore

final class ShareInboxRestartTests: XCTestCase {
    func testFreshInboxReopensPendingBytesButNeverPublishesInterruptedOrImportedIDs() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }

        let now = Date(timeIntervalSince1970: 1_800_000_000)
        let origin = "https://relay.example.invalid"
        let payload = Data([0x00, 0x42, 0xFF])
        let pending = ShareInbox.Manifest(
            id: UUID(), laneID: "synthetic-lane", relayOrigin: origin, text: "Synthetic pending share",
            createdAt: now, attachment: .init(
                name: "fixture.bin", kind: "file", contentType: "application/octet-stream",
                byteCount: Int64(payload.count)
            )
        )
        let complete = root.appendingPathComponent(pending.id.uuidString)
        let manifestFile = complete.appendingPathComponent("manifest.json")
        let payloadFile = complete.appendingPathComponent("payload")
        let interrupted = ShareInbox.Manifest(
            id: UUID(), laneID: pending.laneID, relayOrigin: origin, text: "Synthetic interrupted share",
            createdAt: now.addingTimeInterval(-3_601), attachment: pending.attachment
        )
        let partial = root.appendingPathComponent(interrupted.id.uuidString)

        let manifestBytes: Data
        do {
            let first = ShareInbox(root: root)
            try first.stage(pending, payload: .bytes(payload))
            manifestBytes = try Data(contentsOf: manifestFile)

            // Simulate loss after payload and temp manifest writes, before publication.
            try FileManager.default.createDirectory(at: partial, withIntermediateDirectories: false)
            try payload.write(to: partial.appendingPathComponent("payload"))
            try JSONEncoder().encode(interrupted).write(to: partial.appendingPathComponent("manifest.tmp"))
            try FileManager.default.setAttributes(
                [.modificationDate: interrupted.createdAt], ofItemAtPath: partial.path
            )
        }

        // The staged item must already be readable before import, with no in-memory producer.
        do {
            let reopened = ShareInbox(root: root)
            XCTAssertEqual(try reopened.pendingIDs(), [pending.id])
            let restored = try reopened.read(pending.id, pairedOrigin: origin)
            XCTAssertEqual(restored, pending)
            XCTAssertEqual(try Data(contentsOf: manifestFile), manifestBytes)
            XCTAssertEqual(try Data(contentsOf: payloadFile), payload)
            XCTAssertThrowsError(try reopened.read(pending.id, pairedOrigin: "https://changed.example.invalid")) {
                XCTAssertEqual($0 as? ShareInbox.Refusal, .destinationChanged)
            }
            XCTAssertThrowsError(try reopened.read(interrupted.id, pairedOrigin: origin)) {
                XCTAssertEqual($0 as? ShareInbox.Refusal, .incomplete)
            }
            try reopened.prune(now: now)
            XCTAssertFalse(FileManager.default.fileExists(atPath: partial.path))
            XCTAssertEqual(try reopened.pendingIDs(), [pending.id])
            XCTAssertEqual(try Data(contentsOf: manifestFile), manifestBytes)
            XCTAssertEqual(try Data(contentsOf: payloadFile), payload)

            // Fixture acknowledgment only; no app queue or sending is involved.
            try reopened.finishImport(pending.id)
        }

        let reopenedAfterImport = ShareInbox(root: root)
        XCTAssertTrue(reopenedAfterImport.isImported(pending.id))
        XCTAssertThrowsError(try reopenedAfterImport.stage(pending, payload: .bytes(payload))) {
            XCTAssertEqual($0 as? ShareInbox.Refusal, .duplicateID)
        }
        XCTAssertFalse(FileManager.default.fileExists(atPath: complete.path))
        XCTAssertEqual(try reopenedAfterImport.pendingIDs(), [])
    }
}
