import XCTest
@testable import MaironCore

final class InstallConfirmationTests: XCTestCase {
    private let installUUID = "50127071-5175-4E13-AB5B-A3C5E5C780D5"
    private let confirmed = "2026-12-16T18:30:37Z"
    private let now = Date(timeIntervalSince1970: 1_800_000_000) // after the receipt time

    private var identity: InstallConfirmation.Identity {
        InstallConfirmation.Identity(
            bundleURL: URL(fileURLWithPath: "/private/var/containers/Bundle/Application/\(installUUID)/Mairon.app"),
            bundle: "local.mairon.prototype", version: "0.7.9", build: "314")!
    }

    private func receipt(schema: Int = 1, bundle: String = "local.mairon.prototype", version: String = "0.7.9",
                         build: String = "314", generation: String? = nil, confirmedAt: String? = nil) -> Data {
        let g = generation ?? identity.generation
        let t = confirmedAt ?? confirmed
        return Data("{\"schema\":\(schema),\"bundle\":\"\(bundle)\",\"version\":\"\(version)\",\"build\":\"\(build)\",\"generation\":\"\(g)\",\"confirmedAt\":\"\(t)\"}".utf8)
    }

    func testMatchingReceiptReturnsConfirmedDate() {
        let expected = ISO8601DateFormatter().date(from: confirmed)
        XCTAssertEqual(InstallConfirmation.verifiedDate(receipt: receipt(), matching: identity, now: now), expected)
    }

    func testStaleGenerationFromReplacedInstallIsRejected() {
        XCTAssertNil(InstallConfirmation.verifiedDate(
            receipt: receipt(generation: String(repeating: "0", count: 64)), matching: identity, now: now))
    }

    func testWrongBuildIsRejectedEvenWithMatchingGeneration() {
        XCTAssertNil(InstallConfirmation.verifiedDate(receipt: receipt(build: "999"), matching: identity, now: now))
    }

    func testWrongBundleOrVersionRejected() {
        XCTAssertNil(InstallConfirmation.verifiedDate(receipt: receipt(bundle: "other.app"), matching: identity, now: now))
        XCTAssertNil(InstallConfirmation.verifiedDate(receipt: receipt(version: "0.8.0"), matching: identity, now: now))
    }

    func testMalformedOversizedOrUnknownSchemaRejected() {
        XCTAssertNil(InstallConfirmation.verifiedDate(receipt: Data("{".utf8), matching: identity, now: now))
        XCTAssertNil(InstallConfirmation.verifiedDate(receipt: Data(repeating: 32, count: 3_000), matching: identity, now: now))
        XCTAssertNil(InstallConfirmation.verifiedDate(receipt: receipt(schema: 2), matching: identity, now: now))
    }

    func testNoncanonicalOrFutureTimestampRejected() {
        XCTAssertNil(InstallConfirmation.verifiedDate(receipt: receipt(confirmedAt: "2026-12-16 18:30:37"), matching: identity, now: now))
        XCTAssertNil(InstallConfirmation.verifiedDate(receipt: receipt(confirmedAt: "2028-01-01T00:00:00Z"), matching: identity, now: now))
    }

    func testIdentityRequiresUUIDParentDirectory() {
        XCTAssertNil(InstallConfirmation.Identity(bundleURL: URL(fileURLWithPath: "/Applications/Mairon.app"),
                                                  bundle: "b", version: "1", build: "1"))
    }

    func testLocalDisplayIsReadableLocalTimeWithZone() {
        let date = ISO8601DateFormatter().date(from: confirmed)!
        let shown = InstallConfirmation.localDisplay(date, timeZone: TimeZone(identifier: "America/Los_Angeles")!,
                                                     locale: Locale(identifier: "en_US_POSIX"))
        let flat = shown.replacingOccurrences(of: "\u{202F}", with: " ")
        XCTAssertTrue(flat.contains("2026") && flat.contains("10:30:37 AM"), shown)
        XCTAssertTrue(shown.hasSuffix("PST"), shown)
    }
}
