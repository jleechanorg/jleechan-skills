import Foundation
import XCTest
@testable import MaironCore

final class InstinctChatTests: XCTestCase {
    func testGreetingAndPollingNeverSubmitWork() throws {
        let id = UUID()
        let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)
        for text in ["Hello?", nil] {
            let request = try client.request(id: id, text: text)
            XCTAssertEqual(request.url?.absoluteString, "https://mac.test:10000/v1/chat")
            let json = try JSONDecoder().decode([String:String].self, from: XCTUnwrap(request.httpBody))
            XCTAssertEqual(json["op"], text == nil ? "status" : "send")
            XCTAssertEqual(json["text"], text)
            XCTAssertEqual(json["id"], id.uuidString.lowercased())
            XCTAssertNil(json["kind"])
            XCTAssertNil(json["host"])
        }
    }

    func testMismatchedOrEmptyRepliesNeverAppearAsInstinct() throws {
        let id = UUID()
        let json = try JSONSerialization.data(withJSONObject: ["id":id.uuidString, "text":"Hello?", "reply":"Hi", "state":"replied"])
        XCTAssertThrowsError(try InstinctChatClient.decode(json, id: UUID(), text: nil))
        XCTAssertThrowsError(try InstinctChatClient.decode(json, id: id, text: "Different"))
        XCTAssertEqual(try InstinctChatClient.decode(json, id: id, text: "Hello?").reply, "Hi")
        let empty = try JSONSerialization.data(withJSONObject: ["id":id.uuidString,"text":"Hello?","state":"replied"])
        XCTAssertThrowsError(try InstinctChatClient.decode(empty, id: id, text: nil))
    }
}
