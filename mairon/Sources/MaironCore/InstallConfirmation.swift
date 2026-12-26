import CryptoKit
import Foundation

/// The time a direct installer confirmed a successful install on this device.
/// This is neither the build time nor an OS-reported installation timestamp.
public struct InstallConfirmation: Decodable {
    public static let receiptFilename = "mairon-install-confirmation-v1.json"
    private static let limit = 2_048
    private let schema: Int
    private let bundle: String
    private let version: String
    private let build: String
    private let generation: String
    private let confirmedAt: String

    public struct Identity {
        let bundle: String
        let version: String
        let build: String
        let generation: String

        public init?(bundleURL: URL, bundle: String, version: String, build: String) {
            guard bundleURL.isFileURL, bundleURL.pathExtension == "app",
                  !bundle.isEmpty, !version.isEmpty, !build.isEmpty,
                  let uuid = UUID(uuidString: bundleURL.deletingLastPathComponent().lastPathComponent) else { return nil }
            self.bundle = bundle
            self.version = version
            self.build = build
            self.generation = SHA256.hash(data: Data(uuid.uuidString.lowercased().utf8))
                .map { String(format: "%02x", $0) }.joined()
        }
    }

    public static func verifiedDate(receipt data: Data, matching identity: Identity, now: Date = Date()) -> Date? {
        guard data.count <= limit, let receipt = try? JSONDecoder().decode(Self.self, from: data), receipt.schema == 1,
              receipt.bundle == identity.bundle, receipt.version == identity.version, receipt.build == identity.build,
              receipt.generation == identity.generation else { return nil }
        let iso = ISO8601DateFormatter()
        guard receipt.confirmedAt.hasSuffix("Z"), let date = iso.date(from: receipt.confirmedAt),
              iso.string(from: date) == receipt.confirmedAt, date <= now.addingTimeInterval(300) else { return nil }
        return date
    }

    /// Do not cache this value in user defaults or carry it over to another install.
    public static func load(bundle: Bundle = .main, fileManager: FileManager = .default) -> Date? {
        guard let id = bundle.bundleIdentifier,
              let version = bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
              let build = bundle.object(forInfoDictionaryKey: "CFBundleVersion") as? String,
              let identity = Identity(bundleURL: bundle.bundleURL, bundle: id, version: version, build: build),
              let dir = fileManager.urls(for: .libraryDirectory, in: .userDomainMask).first,
              let file = try? FileHandle(forReadingFrom: dir.appendingPathComponent(receiptFilename)) else { return nil }
        defer { try? file.close() }
        guard let data = try? file.read(upToCount: limit + 1) else { return nil }
        return verifiedDate(receipt: data, matching: identity)
    }

    public static func localDisplay(_ date: Date, timeZone: TimeZone = .autoupdatingCurrent,
                                    locale: Locale = .autoupdatingCurrent) -> String {
        let formatter = DateFormatter()
        formatter.locale = locale
        formatter.timeZone = timeZone
        formatter.dateStyle = .medium
        formatter.timeStyle = .medium
        let zone = timeZone.abbreviation(for: date) ?? timeZone.identifier
        return "\(formatter.string(from: date)) \(zone)"
    }
}
