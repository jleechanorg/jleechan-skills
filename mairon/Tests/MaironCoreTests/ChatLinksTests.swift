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
