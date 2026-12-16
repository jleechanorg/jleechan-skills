import Foundation
import XCTest
@testable import MaironCore

final class ShareItemClassifierTests: XCTestCase {
    private typealias Classifier = ShareItemClassifier

    func testWebURLAndPlainTextBecomeMessageTextWithNoteFirst() throws {
        let url = try XCTUnwrap(URL(string: "https://example.test/path?q=one%20two"))
        let result = try Classifier.classify(
            [.text("  Selected text  "), .url(url, title: "  Page  ")],
            note: "  My note  "
        )
        XCTAssertEqual(result.text, "My note\nSelected text\nPage https://example.test/path?q=one%20two")
        XCTAssertNil(result.attachment)
        let urlOnly = try Classifier.classify([.url(url)], attachmentsAllowed: false)
        XCTAssertEqual(urlOnly.text, url.absoluteString)
        XCTAssertNil(urlOnly.attachment)
        XCTAssertEqual(try Classifier.classify([.text("Only text")]).text, "Only text")
    }

    func testFileURLStaysAnAttachmentAndIsNotOpened() throws {
        let url = URL(fileURLWithPath: "/synthetic-only/nonexistent.pdf")
        let result = try Classifier.classify(
            [.url(url, title: "Not message text", fileMetadata: .init(
                name: "fixture.pdf", contentType: "application/pdf", byteCount: 12
            ))],
            note: "My note"
        )
        XCTAssertEqual(result.text, "My note")
        let attachment = try XCTUnwrap(result.attachment)
        XCTAssertEqual(attachment.kind, .file)
        XCTAssertEqual(attachment.name, "fixture.pdf")
        XCTAssertEqual(attachment.contentType, "application/pdf")
        XCTAssertEqual(attachment.payload, .file(url, byteCount: 12))
        assertRejected([.url(url)], .missingFileMetadata)
    }

    func testImageAndWebURLKeepOneOriginalAttachment() throws {
        let url = try XCTUnwrap(URL(string: "https://example.test/"))
        let bytes = Data([0xff, 0xd8, 0xff, 0xd9])
        let result = try Classifier.classify(
            [.media(.image, name: "photo.jpg", contentType: "image/jpeg", payload: .bytes(bytes)),
             .url(url)],
            note: "Look"
        )
        XCTAssertEqual(result.text, "Look\nhttps://example.test/")
        XCTAssertEqual(result.attachment?.kind, .image)
        XCTAssertEqual(result.attachment?.payload, .bytes(bytes))
    }

    func testNormalizedMediaKindsAndLaneCapabilities() throws {
        let url = URL(fileURLWithPath: "/synthetic-only/movie.mov")
        let movie = Classifier.Item.media(.movie, name: "clip.mov", contentType: "video/quicktime",
                                         payload: .file(url, byteCount: 1))
        XCTAssertEqual(try Classifier.classify([movie], allowedKinds: [.video]).attachment?.kind, .video)
        XCTAssertEqual(try Classifier.classify([
            .media(.video, name: "clip.mp4", contentType: "video/mp4", payload: .bytes(Data([1])))
        ]).attachment?.kind, .video)
        XCTAssertEqual(try Classifier.classify([
            .media(.data, name: "fixture.pdf", contentType: "application/pdf", payload: .bytes(Data([1])))
        ]).attachment?.kind, .file)
        assertRejected([movie], .attachmentsNotAllowed, attachmentsAllowed: false)
        assertRejected([movie], .kindNotAllowed(.video), allowedKinds: [.image])
        XCTAssertEqual(try Classifier.classify([.text("Still allowed")], attachmentsAllowed: false).text,
                       "Still allowed")
    }

    func testTwoAttachmentsAndUnsupportedRepresentationsAreRefused() throws {
        let image = Classifier.Item.media(.image, name: "one.png", contentType: "image/png",
                                         payload: .bytes(Data([1])))
        assertRejected([image, image], .multipleAttachments)
        assertRejected([.unsupported], .unsupportedRepresentation)
        let nonWebURL = try XCTUnwrap(URL(string: "mailto:fixture@example.test"))
        assertRejected([.url(nonWebURL)], .invalidWebURL)
        let credentialURL = try XCTUnwrap(URL(string: "https://fixture:synthetic@example.test/"))
        assertRejected([.url(credentialURL)], .invalidWebURL)
    }

    func testSizeBoundariesUseMetadataWithoutReadingFiles() throws {
        let url = URL(fileURLWithPath: "/synthetic-only/size-fixture")
        func file(_ byteCount: Int64) -> Classifier.Item {
            .url(url, fileMetadata: .init(name: "fixture", contentType: nil, byteCount: byteCount))
        }
        let maximum = Int64(32 * 1024 * 1024)
        XCTAssertEqual(try Classifier.classify([file(maximum)]).attachment?.payload,
                       .file(url, byteCount: maximum))
        assertRejected([file(maximum + 1)], .attachmentTooLarge)
        assertRejected([file(0)], .emptyAttachment)
        assertRejected([file(-1)], .emptyAttachment)
        assertRejected([.media(.image, name: "empty.png", contentType: "image/png",
                               payload: .bytes(Data()))], .emptyAttachment)
    }

    func testBlankPayloadIsRefusedEvenWithANote() {
        XCTAssertThrowsError(try Classifier.classify([.text(" \n ")], note: "A note")) { error in
            XCTAssertEqual(error as? Classifier.Refusal, .emptyShare)
        }
    }

    private func assertRejected(
        _ items: [Classifier.Item],
        _ expected: Classifier.Refusal,
        attachmentsAllowed: Bool = true,
        allowedKinds: Set<Classifier.Kind>? = nil,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertThrowsError(try Classifier.classify(
            items, attachmentsAllowed: attachmentsAllowed, allowedKinds: allowedKinds
        ), file: file, line: line) { error in
            XCTAssertEqual(error as? Classifier.Refusal, expected, file: file, line: line)
        }
    }
}
