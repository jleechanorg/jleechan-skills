import Foundation

/// A persisted index for one verified device binding. The UUID is a stable,
/// non-secret local identifier supplied by the app, not a token or account label.
public struct AttentionDeviceIndex: Codable, Sendable {
    public let binding: UUID
    private var attention = Attention()
    private var alertAttempts: Set<UUID> = []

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
    /// schedule. A repeated ID is not a new attempt, even after app restart.
    public mutating func recordAlertAttempt(_ id: UUID) throws -> Bool {
        if alertAttempts.contains(id) { return false }
        guard alertAttempts.count < 1_024 else { throw AttentionDeviceStore.Error.attemptIndexFull }
        return alertAttempts.insert(id).inserted
    }

    fileprivate var isValidForStorage: Bool {
        alertAttempts.count <= 1_024 && attention.canPersist(for: binding.uuidString)
    }
}

/// Account activation must be driven by a verified pairing, not by notification
/// payloads. The app creates one actor per local file, outside view lifetimes.
public actor AttentionDeviceStore {
    public enum Error: Swift.Error, Equatable {
        case inactiveBinding, invalidIndex, oversizedIndex, attemptIndexFull
    }

    private struct DiskIndex: Codable {
        let version: Int
        let index: AttentionDeviceIndex
    }

    private static let maxBytes = 256 * 1_024
    private let directory: URL
    private let file: URL
    private var activeBinding: UUID?

    /// Pass a dedicated directory inside this app's private device storage.
    public init(directory: URL) {
        self.directory = directory
        file = directory.appendingPathComponent("attention-index.json")
    }

    public func activate(binding: UUID) throws -> AttentionDeviceIndex {
        activeBinding = nil
        let previous = try read()
        activeBinding = binding
        if let previous, previous.binding == binding { return previous }
        return AttentionDeviceIndex(binding: binding)
    }

    public func save(_ index: AttentionDeviceIndex) throws {
        guard activeBinding == index.binding else { throw Error.inactiveBinding }
        guard index.isValidForStorage else { throw Error.invalidIndex }
        let data = try JSONEncoder().encode(DiskIndex(version: 1, index: index))
        guard data.count <= Self.maxBytes else { throw Error.oversizedIndex }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        try data.write(to: file, options: .atomic)
    }

    /// Ignore a stale revocation; never delete the newer account's file.
    public func revoke(binding: UUID) throws {
        guard activeBinding == binding else { return }
        activeBinding = nil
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
