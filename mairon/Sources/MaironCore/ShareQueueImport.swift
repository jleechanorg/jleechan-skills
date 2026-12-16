import Foundation

public enum ShareQueueSaveResult: Equatable, Sendable {
    case saved
    case alreadySaved
}

/// The eventual app adapter owns the real queue and attachment storage. This
/// interface never flushes the queue or changes an existing delivery state.
public protocol ShareQueueWriter {
    /// Insert at most once using the original UUID, lane and origin. Consume the
    /// staged payload before returning `.saved`; a reference into the inbox is
    /// not a durable save. Return `.alreadySaved` only for the same staged item,
    /// without writing or resetting its phase. Throw on conflict or failure.
    func saveIfAbsent(_ manifest: ShareInbox.Manifest, payloadAt payloadURL: URL?) throws -> ShareQueueSaveResult
}

public struct ShareQueueImport {
    public enum Result: Equatable, Sendable {
        case saved, alreadySaved, alreadyAcknowledged
    }

    private let inbox: ShareInbox
    private let queue: any ShareQueueWriter

    public init(inbox: ShareInbox, queue: any ShareQueueWriter) {
        self.inbox = inbox
        self.queue = queue
    }

    /// Called by a single importer. A retry after a save but before acknowledgment
    /// is safe only if the adapter preserves its durable UUID deduplication.
    public func run(_ id: UUID, pairedOrigin: String?) throws -> Result {
        let manifest: ShareInbox.Manifest
        do {
            manifest = try inbox.read(id, pairedOrigin: pairedOrigin)
        } catch ShareInbox.Refusal.alreadyImported {
            // The marker is already durable. Retry only residual disk cleanup.
            try inbox.finishImport(id)
            return .alreadyAcknowledged
        }
        let payloadURL = manifest.attachment.map {
            inbox.root.appendingPathComponent(manifest.id.uuidString, isDirectory: true)
                .appendingPathComponent($0.file)
        }
        let saved = try queue.saveIfAbsent(manifest, payloadAt: payloadURL)
        try inbox.finishImport(manifest.id)
        return saved == .saved ? .saved : .alreadySaved
    }
}
