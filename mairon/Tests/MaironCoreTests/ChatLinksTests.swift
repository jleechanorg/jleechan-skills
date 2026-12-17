import Foundation
import XCTest
@testable import MaironCore

final class ChatLinksTests: XCTestCase {
    func testPreservesTextAndLinksOnlyExpectedRanges() {
        let text = "Read (https://example.invalid/a(b)?x=1&y=2).\nThen HTTPS://example.invalid/two!"
        let result = ChatLinks.formatted(text)
        XCTAssertEqual(String(result.characters), text)
        XCTAssertEqual(result.runs.compactMap { run in
            run.link.map { _ in String(result[run.range].characters) }
        }, ["https://example.invalid/a(b)?x=1&y=2", "HTTPS://example.invalid/two"])
    }

    func testUnsafeAndMalformedDestinationsArePlainText() {
        let text = "http://example.invalid file:///tmp/x javascript:https://example.invalid https://@example.invalid https:///bad https://bad\\path https://user:pass@example.invalid"
        let result = ChatLinks.formatted(text)
        XCTAssertEqual(String(result.characters), text)
        XCTAssertTrue(result.runs.allSatisfy { $0.link == nil })
    }
}

extension ChatLinksTests {
    func testBrowserShortcutRoundTripsExactPathAndStableLocalIdentity() throws {
        let original = try XCTUnwrap(WebChatShortcut(name: "  Browser bot  ",
                                                     address: "https://example.invalid/bot/fixture-42"))
        XCTAssertEqual(original.name, "Browser bot")
        let data = try JSONEncoder().encode([original])
        let stored = try XCTUnwrap(JSONDecoder().decode([WebChatShortcut].self, from: data).first)
        XCTAssertEqual(stored, original)
        XCTAssertEqual(stored.id, original.id)
        XCTAssertEqual(stored.url?.absoluteString, "https://example.invalid/bot/fixture-42")
        XCTAssertEqual(WebChatShortcut(name: "Web entry", address: "https://example.invalid/")?.url?.path, "/")
    }

    func testBrowserShortcutRejectsNonWebAndCredentialBearingLinks() {
        for address in ["example.invalid", "https:///missing-host", "http://example.invalid/",
                        "file:///tmp/path", "javascript:alert(1)", "https://fake@example.invalid/",
                        "https://x:y@example.invalid/", "https://example.invalid/?t=fixture",
                        "https://example.invalid/#fixture", "https://example.invalid/a b",
                        "https://example.invalid/\\path", "https://example.invalid/a\nb"] {
            XCTAssertNil(WebChatShortcut(name: "Fixture", address: address), address)
        }
        XCTAssertNil(WebChatShortcut(name: "   ", address: "https://example.invalid/"))
    }

    func testBrowserShortcutDoesNotOpenAnInvalidAddressFromStoredData() throws {
        let original = try XCTUnwrap(WebChatShortcut(name: "Fixture", address: "https://example.invalid/"))
        let data = try JSONEncoder().encode(original)
        var json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        json["address"] = "file:///tmp/path"
        let altered = try JSONDecoder().decode(WebChatShortcut.self,
                                              from: JSONSerialization.data(withJSONObject: json))
        XCTAssertNil(altered.url)
    }
}
