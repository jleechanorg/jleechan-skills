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
            XCTAssertEqual(json["lane"], "instinct")
            XCTAssertEqual(json["text"], text)
            XCTAssertEqual(json["id"], id.uuidString.lowercased())
            XCTAssertNil(json["kind"])
            XCTAssertNil(json["host"])
        }
        let custom = try client.request(id: id, text: "Morning", lane: "review")
        let customBody = try JSONDecoder().decode([String:String].self, from: XCTUnwrap(custom.httpBody))
        XCTAssertEqual(customBody["lane"], "review")
        let laneRequest = try client.lanesRequest()
        XCTAssertEqual(try JSONDecoder().decode([String:String].self, from: XCTUnwrap(laneRequest.httpBody)), ["op":"lanes"])
        XCTAssertThrowsError(try client.request(id: id, text: "x", lane: "  "))
        XCTAssertThrowsError(try client.request(id: id, text: String(repeating: "x", count: InstinctChatClient.maxTextBytes + 1)))
    }

    func testMismatchedOrEmptyRepliesNeverAppearAsInstinct() throws {
        let id = UUID()
        let json = try JSONSerialization.data(withJSONObject: ["id":id.uuidString, "text":"Hello?", "reply":"Hi", "state":"replied"])
        XCTAssertThrowsError(try InstinctChatClient.decode(json, id: UUID(), text: nil))
        XCTAssertThrowsError(try InstinctChatClient.decode(json, id: id, text: "Different"))
        XCTAssertEqual(try InstinctChatClient.decode(json, id: id, text: "Hello?").reply, "Hi")
        let empty = try JSONSerialization.data(withJSONObject: ["id":id.uuidString,"text":"Hello?","state":"replied"])
        XCTAssertThrowsError(try InstinctChatClient.decode(empty, id: id, text: nil))

        let wrongLane = try JSONSerialization.data(withJSONObject: ["id":id.uuidString,"text":"Hello?","reply":"Hi","state":"replied","lane":"instinct"])
        XCTAssertThrowsError(try InstinctChatClient.decode(wrongLane, id: id, text: "Hello?", lane: "review"))
        let legacyTurn = try InstinctChatClient.decode(json, id: id, text: "Hello?", lane: "review")
        XCTAssertNil(legacyTurn.lane)
        XCTAssertNil(legacyTurn.media)
        let mediaTurn = try JSONSerialization.data(withJSONObject: ["id":id.uuidString,"text":"Hello?","reply":"Hi","state":"replied","lane":"review","media":[["id":"pic-1","kind":"image","label":"after"]]])
        let decoded = try InstinctChatClient.decode(mediaTurn, id: id, text: "Hello?", lane: "review")
        XCTAssertEqual(decoded.media, [ChatMedia(id: "pic-1", kind: "image", label: "after")])
        let badMediaTurn = try JSONSerialization.data(withJSONObject: ["id":id.uuidString,"text":"Hello?","reply":"Hi","state":"replied","lane":"review","media":[["id":"sound-1","kind":"audio"]]])
        XCTAssertThrowsError(try InstinctChatClient.decode(badMediaTurn, id: id, text: "Hello?", lane: "review"))
    }

    func testLaneListValidationAndIdentity() throws {
        let data = try JSONSerialization.data(withJSONObject: ["lanes":[
            ["id":"instinct","name":"Instinct","kind":"messages","online":true],
            ["id":"review","name":"Review","kind":"assistant","online":false]
        ]])
        let lanes = try InstinctChatClient.decodeLanes(data)
        XCTAssertEqual(lanes.map(\.id), ["instinct", "review"])
        XCTAssertEqual(lanes[0], ChatLane(id: "instinct", name: "Instinct", kind: "messages", online: true))
        XCTAssertThrowsError(try InstinctChatClient.decodeLanes(JSONSerialization.data(withJSONObject: ["lanes":[
            ["id":"same","name":"One","kind":"messages","online":true],
            ["id":"same","name":"Two","kind":"assistant","online":false]
        ]])))
        XCTAssertThrowsError(try InstinctChatClient.decodeLanes(JSONSerialization.data(withJSONObject: ["lanes":[
            ["id":"","name":"Instinct","kind":"messages","online":true]
        ]])))
    }

    func testMediaRequestAndResponseValidation() throws {
        let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)
        let id = UUID()
        let attachment = ChatMedia(id: "asset-123", kind: "image", label: "before")
        let request = try client.mediaRequest(lane: "review", id: id, attachment: attachment)
        XCTAssertEqual(request.url?.absoluteString, "https://mac.test:10000/v1/chat")
        let body = try JSONDecoder().decode([String:String].self, from: XCTUnwrap(request.httpBody))
        XCTAssertEqual(body, ["op":"media", "lane":"review", "id":id.uuidString.lowercased(), "attachment":"asset-123"])
        XCTAssertThrowsError(try client.mediaRequest(lane: "review", id: id, attachment: ChatMedia(id: "asset", kind: "audio")))
        XCTAssertThrowsError(try client.mediaRequest(lane: "review", id: id, attachment: ChatMedia(id: "asset", kind: "image", label: "middle")))

        let bytes = Data([0x89, 0x50, 0x4e, 0x47])
        XCTAssertEqual(try InstinctChatClient.validateMediaResponse(bytes, contentType: "image/png; charset=binary", contentLength: bytes.count, kind: "image"), bytes)
        XCTAssertThrowsError(try InstinctChatClient.validateMediaResponse(bytes, contentType: "video/mp4", contentLength: bytes.count, kind: "image"))
        XCTAssertThrowsError(try InstinctChatClient.validateMediaResponse(Data(), contentType: "image/png", contentLength: 0, kind: "image"))
        XCTAssertThrowsError(try InstinctChatClient.validateMediaResponse(bytes, contentType: "image/png", contentLength: InstinctChatClient.maxMediaBytes + 1, kind: "image"))
        XCTAssertThrowsError(try InstinctChatClient.validateStatus(503)) { error in
            XCTAssertEqual(error as? InstinctClientError, .server(503))
        }
    }
}
