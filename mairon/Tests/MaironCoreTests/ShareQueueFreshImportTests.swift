import Foundation
import XCTest
@testable import MaironCore

final class ShareQueueFreshImportTests: XCTestCase {
    private final class EmptyFixtureQueue: ShareQueueWriter {
        let file: URL
        private(set) var calls = 0

        init(file: URL) { self.file = file }

        func saveIfAbsent(_ manifest: ShareInbox.Manifest, payloadAt payloadURL: URL?) throws -> ShareQueueSaveResult {
            calls += 1
            XCTAssertNil(payloadURL)
            if FileManager.default.fileExists(atPath: file.path) {
                let saved = try JSONDecoder().decode(ShareInbox.Manifest.self, from: Data(contentsOf: file))
                guard saved == manifest else { throw CocoaError(.fileWriteFileExists) }
                return .alreadySaved
            }
            try JSONEncoder().encode(manifest).write(to: file, options: .atomic)
            return .saved
        }
    }

    func testFirstImporterFindsTextOnlyShareAfterProducerGoesAway() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        let inboxRoot = root.appendingPathComponent("inbox")
        let origin = "https://relay.example.invalid"
        let original = ShareInbox.Manifest(
            id: UUID(), laneID: "original-lane", relayOrigin: origin, text: "Synthetic text-only share",
            createdAt: Date(timeIntervalSince1970: 1_800_000_000), attachment: nil
        )
        do {
            let producer = ShareInbox(root: inboxRoot)
            try producer.stage(original)
        }

        // The fixture has no previously saved turn and no producer-side in-memory state.
        let reopened = ShareInbox(root: inboxRoot)
        let queueFile = root.appendingPathComponent("fixture-queue.json")
        XCTAssertFalse(FileManager.default.fileExists(atPath: queueFile.path))
        XCTAssertEqual(try reopened.pendingIDs(), [original.id])
        let idFromDisk = try XCTUnwrap(try reopened.pendingIDs().first)
        let queue = EmptyFixtureQueue(file: queueFile)
        let importer = ShareQueueImport(inbox: reopened, queue: queue)
        XCTAssertEqual(try importer.run(idFromDisk, pairedOrigin: origin), .saved)
        XCTAssertEqual(queue.calls, 1)
        XCTAssertEqual(try JSONDecoder().decode(ShareInbox.Manifest.self, from: Data(contentsOf: queueFile)), original)
        XCTAssertTrue(reopened.isImported(idFromDisk))
        XCTAssertEqual(try reopened.pendingIDs(), [])
    }
}
