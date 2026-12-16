import Foundation
import XCTest
@testable import MaironCore

final class ShareQueueImportTests: XCTestCase {
    private let origin = "https://relay.example.invalid"
    private let imageBytes = Data([0x89, 0x50, 0x4E, 0x47])

    private enum Fault: Error, Equatable {
        case beforeSave, afterSave, conflict
    }

    /// Fixture only: store the original manifest and bytes with the queue state in one file.
    private final class FixtureQueue: ShareQueueWriter {
        struct Record: Codable, Equatable {
            enum Phase: String, Codable { case queued, uncertain }
            let manifest: ShareInbox.Manifest
            let payload: Data?
            var phase: Phase
        }

        let file: URL
        var fault: Fault?
        private(set) var calls = 0
        private(set) var inserts = 0

        init(file: URL, fault: Fault? = nil) {
            self.file = file
            self.fault = fault
        }

        func records() throws -> [Record] {
            guard FileManager.default.fileExists(atPath: file.path) else { return [] }
            return try JSONDecoder().decode([Record].self, from: Data(contentsOf: file))
        }

        func save(_ records: [Record]) throws {
            try JSONEncoder().encode(records).write(to: file, options: .atomic)
        }

        func saveIfAbsent(_ manifest: ShareInbox.Manifest, payloadAt payloadURL: URL?) throws -> ShareQueueSaveResult {
            calls += 1
            if fault == .beforeSave { throw Fault.beforeSave }
            let bytes = try payloadURL.map { try Data(contentsOf: $0) }
            var list = try records()
            if let existing = list.first(where: { $0.manifest.id == manifest.id }) {
                guard existing.manifest == manifest, existing.payload == bytes else { throw Fault.conflict }
                return .alreadySaved
            }
            list.append(Record(manifest: manifest, payload: bytes, phase: .queued))
            try save(list)
            inserts += 1
            if fault == .afterSave { throw Fault.afterSave }
            return .saved
        }
    }

    private func fixture(_ test: (ShareInbox, URL, ShareInbox.Manifest) throws -> Void) throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        let inbox = ShareInbox(root: root.appendingPathComponent("inbox"))
        let manifest = ShareInbox.Manifest(
            id: UUID(), laneID: "original-lane", relayOrigin: origin, text: "Synthetic share",
            createdAt: Date(timeIntervalSince1970: 1_800_000_000),
            attachment: .init(name: "fixture.png", kind: "image", contentType: "image/png",
                              byteCount: Int64(imageBytes.count))
        )
        try inbox.stage(manifest, payload: .bytes(imageBytes))
        try test(inbox, root.appendingPathComponent("fixture-queue.json"), manifest)
    }

    func testOrdinarySaveCreatesOneRecordBeforeAcknowledgment() throws {
        try fixture { inbox, file, manifest in
            let queue = FixtureQueue(file: file)
            let importer = ShareQueueImport(inbox: inbox, queue: queue)
            XCTAssertEqual(try importer.run(manifest.id, pairedOrigin: origin), .saved)
            XCTAssertEqual(try queue.records(), [.init(manifest: manifest, payload: imageBytes, phase: .queued)])
            XCTAssertEqual(queue.inserts, 1)
            XCTAssertTrue(inbox.isImported(manifest.id))
            XCTAssertEqual(try inbox.pendingIDs(), [])
            XCTAssertFalse(FileManager.default.fileExists(atPath: inbox.root.appendingPathComponent(manifest.id.uuidString).path))
        }
    }

    func testOriginMismatchNeverCallsQueueAndSaveFailureLeavesPending() throws {
        try fixture { inbox, file, manifest in
            let queue = FixtureQueue(file: file, fault: .beforeSave)
            let importer = ShareQueueImport(inbox: inbox, queue: queue)
            for wrongOrigin in ["https://changed.example.invalid", nil] as [String?] {
                XCTAssertThrowsError(try importer.run(manifest.id, pairedOrigin: wrongOrigin)) {
                    XCTAssertEqual($0 as? ShareInbox.Refusal, .destinationChanged)
                }
            }
            XCTAssertEqual(queue.calls, 0)
            XCTAssertThrowsError(try importer.run(manifest.id, pairedOrigin: origin)) {
                XCTAssertEqual($0 as? Fault, .beforeSave)
            }
            XCTAssertEqual(queue.calls, 1)
            XCTAssertEqual(try queue.records(), [])
            XCTAssertFalse(inbox.isImported(manifest.id))
            XCTAssertEqual(try inbox.pendingIDs(), [manifest.id])
            XCTAssertEqual(try inbox.read(manifest.id, pairedOrigin: origin), manifest)
        }
    }

    func testReopenAfterSaveBeforeAcknowledgmentReusesExactQueuedRecord() throws {
        try fixture { inbox, file, manifest in
            do {
                let queue = FixtureQueue(file: file, fault: .afterSave)
                let importer = ShareQueueImport(inbox: inbox, queue: queue)
                // Return an error after the atomic save to model the unacknowledged boundary.
                XCTAssertThrowsError(try importer.run(manifest.id, pairedOrigin: origin)) {
                    XCTAssertEqual($0 as? Fault, .afterSave)
                }
                XCTAssertEqual(try queue.records(), [.init(manifest: manifest, payload: imageBytes, phase: .queued)])
                XCTAssertFalse(inbox.isImported(manifest.id))
                XCTAssertEqual(try inbox.pendingIDs(), [manifest.id])
            }

            let savedBytes = try Data(contentsOf: file)
            let reopenedInbox = ShareInbox(root: inbox.root)
            let reopenedQueue = FixtureQueue(file: file)
            let retry = ShareQueueImport(inbox: reopenedInbox, queue: reopenedQueue)
            XCTAssertEqual(try retry.run(manifest.id, pairedOrigin: origin), .alreadySaved)
            XCTAssertEqual(reopenedQueue.inserts, 0)
            XCTAssertEqual(try reopenedQueue.records(), [.init(manifest: manifest, payload: imageBytes, phase: .queued)])
            XCTAssertEqual(try Data(contentsOf: file), savedBytes)
            XCTAssertEqual(try reopenedInbox.pendingIDs(), [])
            XCTAssertTrue(reopenedInbox.isImported(manifest.id))
        }
    }

    func testCleanupRetriesPreserveUncertainRecordAndDoNotReenqueue() throws {
        try fixture { inbox, file, manifest in
            let queue = FixtureQueue(file: file)
            try queue.save([.init(manifest: manifest, payload: imageBytes, phase: .uncertain)])
            let queueBytes = try Data(contentsOf: file)
            let importer = ShareQueueImport(inbox: inbox, queue: queue)
            XCTAssertEqual(try importer.run(manifest.id, pairedOrigin: origin), .alreadySaved)
            XCTAssertEqual(queue.calls, 1)
            XCTAssertEqual(queue.inserts, 0)

            // A residual item can remain after marker write but before directory removal.
            let residual = inbox.root.appendingPathComponent(manifest.id.uuidString)
            try FileManager.default.createDirectory(at: residual, withIntermediateDirectories: false)
            try JSONEncoder().encode(manifest).write(to: residual.appendingPathComponent("manifest.json"))
            let retryQueue = FixtureQueue(file: file, fault: .beforeSave)
            let reopened = ShareInbox(root: inbox.root)
            let cleanup = ShareQueueImport(inbox: reopened, queue: retryQueue)
            XCTAssertEqual(try cleanup.run(manifest.id, pairedOrigin: origin), .alreadyAcknowledged)
            XCTAssertEqual(try cleanup.run(manifest.id, pairedOrigin: origin), .alreadyAcknowledged)
            XCTAssertFalse(FileManager.default.fileExists(atPath: residual.path))
            XCTAssertEqual(retryQueue.calls, 0)
            XCTAssertEqual(try retryQueue.records().first?.phase, .uncertain)
            XCTAssertEqual(try Data(contentsOf: file), queueBytes)
        }
    }

    func testConflictingSavedIdentityDoesNotAcknowledgeOrReplaceRecord() throws {
        try fixture { inbox, file, manifest in
            let queue = FixtureQueue(file: file)
            let conflict = ShareInbox.Manifest(id: manifest.id, laneID: "other-lane", relayOrigin: origin,
                                               text: manifest.text, createdAt: manifest.createdAt,
                                               attachment: manifest.attachment)
            let record = FixtureQueue.Record(manifest: conflict, payload: imageBytes, phase: .queued)
            try queue.save([record])
            let importer = ShareQueueImport(inbox: inbox, queue: queue)
            XCTAssertThrowsError(try importer.run(manifest.id, pairedOrigin: origin)) {
                XCTAssertEqual($0 as? Fault, .conflict)
            }
            XCTAssertEqual(try queue.records(), [record])
            XCTAssertEqual(try inbox.pendingIDs(), [manifest.id])
            XCTAssertFalse(inbox.isImported(manifest.id))
        }
    }
}
