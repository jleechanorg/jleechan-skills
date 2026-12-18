import Foundation
import XCTest
@testable import MaironCore

final class ConversationStartupScopeTests: XCTestCase {
    private let origin = "https://example.invalid/"
    private let nonce = "c0c6017f-fff9-4773-9512-e9552b838642"
    private let revision = String(repeating: "a", count: 64)

    func testRestoresOnlyTheVerifiedPairingAndRevision() throws {
        let suite = "test.startup-scope.\(UUID())"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let scope = try XCTUnwrap(ConversationStartupScope(origin: origin, pairing: nonce, revision: revision))
        var store = ThreadStore()
        let row = ThreadItem(guid: "synthetic-newest", ts: 1, fromMe: false, text: "Fixture only", origin: "imessage")
        _ = store.apply(ThreadPage(items: [row], epoch: "synthetic-epoch"), kind: .newest)
        defaults.set(try JSONEncoder().encode(store.persisted()), forKey: scope.threadKey)
        defaults.set("fixture draft", forKey: scope.draftKey)
        let restored = scope.restore(from: defaults)
        XCTAssertEqual(restored.thread.items.map(\.guid), ["synthetic-newest"])
        XCTAssertEqual(restored.draft, "fixture draft")
        for wrong in [ConversationStartupScope(origin: "https://other.invalid/", pairing: nonce, revision: revision),
                      ConversationStartupScope(origin: origin, pairing: UUID().uuidString, revision: revision),
                      ConversationStartupScope(origin: origin, pairing: nonce, revision: String(repeating: "b", count: 64))] {
            let result = try XCTUnwrap(wrong).restore(from: defaults)
            XCTAssertTrue(result.thread.items.isEmpty)
            XCTAssertTrue(result.draft.isEmpty)
        }
        XCTAssertNil(ConversationStartupScope(origin: origin, pairing: nil, revision: revision))
        XCTAssertNil(ConversationStartupScope(origin: origin, pairing: nonce, revision: nil))
    }
}
