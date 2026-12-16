import Foundation

/// A persisted index for one verified device binding. The UUID is a stable,
/// non-secret local identifier supplied by the app, not a token or account label.
public struct AttentionDeviceIndex: Codable, Sendable {
    private static let maxAlertAttempts = 1_024
    public let binding: UUID
    private var attention = Attention()
    private var alertAttempts: [UUID] = []
    fileprivate var writeToken: UUID? = nil

    private enum CodingKeys: String, CodingKey {
        case binding, attention, alertAttempts
    }

    public init(binding: UUID) {
        self.binding = binding
    }

    public mutating func apply(stale: Bool = false,
                               replies: [Attention.Reply]? = nil,
                               decisions: [Attention.Decision]? = nil)
    -> (unread: Int, decisions: Int, alerts: Int) {
        attention.apply(scope: binding.uuidString, stale: stale, replies: replies, decisions: decisions)
    }

    /// A future delivery coordinator must save this before asking the OS to
    /// schedule. Repeated IDs in the bounded recent-attempt window remain
    /// deduplicated after app restart; a new ID rotates out the oldest entry.
    /// The reducer retains already-seen item state after an ID leaves this window.
    public mutating func recordAlertAttempt(_ id: UUID) throws -> Bool {
        if alertAttempts.contains(id) { return false }
        alertAttempts.append(id)
        if alertAttempts.count > Self.maxAlertAttempts { alertAttempts.removeFirst() }
        return true
    }

    fileprivate var isValidForStorage: Bool {
        alertAttempts.count <= Self.maxAlertAttempts && attention.canPersist(for: binding.uuidString)
    }
}

/// Account activation must be driven by a verified pairing, not by notification
/// payloads. The app creates one actor per local file, outside view lifetimes.
public actor AttentionDeviceStore {
    public enum Error: Swift.Error, Equatable {
        case inactiveBinding, staleSnapshot, invalidIndex, oversizedIndex, attemptIndexFull
    }

    private struct DiskIndex: Codable {
        let version: Int
        let index: AttentionDeviceIndex
    }

    // Oversized/corrupt records are left intact, with no active writer token.
    // No automatic repair or reset: that could revive already attempted alerts.
    private static let maxBytes = 256 * 1_024
    private let directory: URL
    private let file: URL
    private var activeBinding: UUID?
    private var activeWriteToken: UUID?

    /// Pass a dedicated directory inside this app's private device storage.
    public init(directory: URL) {
        self.directory = directory
        file = directory.appendingPathComponent("attention-index.json")
    }

    public func activate(binding: UUID) throws -> AttentionDeviceIndex {
        activeBinding = nil
        activeWriteToken = nil
        let previous = try read()
        let index = previous.flatMap { $0.binding == binding ? $0 : nil } ?? AttentionDeviceIndex(binding: binding)
        activeBinding = binding
        return issueWriteToken(for: index)
    }

    /// Use the returned copy for a subsequent save. Every successful commit or
    /// activation invalidates earlier copies, even for the same stable binding.
    @discardableResult
    public func save(_ index: AttentionDeviceIndex) throws -> AttentionDeviceIndex {
        guard activeBinding == index.binding else { throw Error.inactiveBinding }
        guard let activeWriteToken, index.writeToken == activeWriteToken else { throw Error.staleSnapshot }
        guard index.isValidForStorage else { throw Error.invalidIndex }
        let data = try JSONEncoder().encode(DiskIndex(version: 1, index: index))
        guard data.count <= Self.maxBytes else { throw Error.oversizedIndex }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        try data.write(to: file, options: .atomic)
        return issueWriteToken(for: index)
    }

    private func issueWriteToken(for index: AttentionDeviceIndex) -> AttentionDeviceIndex {
        var current = index
        let token = UUID()
        current.writeToken = token
        activeWriteToken = token
        return current
    }

    /// Ignore a stale revocation; never delete the newer account's file.
    public func revoke(binding: UUID) throws {
        guard activeBinding == binding else { return }
        activeBinding = nil
        activeWriteToken = nil
        if try read()?.binding == binding {
            try FileManager.default.removeItem(at: file)
        }
    }

    private func read() throws -> AttentionDeviceIndex? {
        let handle: FileHandle
        do {
            handle = try FileHandle(forReadingFrom: file)
        } catch let error as CocoaError where error.code == .fileNoSuchFile || error.code == .fileReadNoSuchFile {
            return nil
        }
        defer { try? handle.close() }
        let data = try handle.read(upToCount: Self.maxBytes + 1) ?? Data()
        guard data.count <= Self.maxBytes else { throw Error.oversizedIndex }
        guard let disk = try? JSONDecoder().decode(DiskIndex.self, from: data),
              disk.version == 1, disk.index.isValidForStorage else { throw Error.invalidIndex }
        return disk.index
    }
}
