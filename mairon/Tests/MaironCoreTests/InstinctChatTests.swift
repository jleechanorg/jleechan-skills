import Foundation
import XCTest
@testable import MaironCore

final class InstinctChatTests: XCTestCase {
    func testFreshAppLinkPageExposesMetadataWithoutPersistingOrBindingRows() throws {
        let parent = "11111111-1111-4111-8111-111111111111"
        let child = "22222222-2222-4222-8222-222222222222"
        let body = Data("""
        {"epoch":"test","items":[{"guid":"external","ts":1000,"text":"Same words"}],
         "app_reply_links":{"revision":"paired","edges":[{"child_id":"\(child)","parent_id":"\(parent)","parent_kind":"message_id"}]}}
        """.utf8)
        let first = try InstinctChatClient.decodeThread(body)
        XCTAssertEqual(first.appReplyLinks?.visibleEdges(for: "paired").map(\.parentID), [parent])
        XCTAssertEqual(first.appReplyLinks?.visibleEdges(for: nil), [])
        XCTAssertEqual(first.appReplyLinks?.visibleEdges(for: "different"), [])
        XCTAssertNil(first.items.first?.turn)
        XCTAssertNil(first.items.first?.replyTo)
        var store = ThreadStore()
        store.apply(first, kind: .newest)
        let persisted = try JSONEncoder().encode(store.persisted())
        let raw = try XCTUnwrap(String(data: persisted, encoding: .utf8))
        XCTAssertFalse(raw.contains(parent))
        XCTAssertFalse(raw.contains(child))
        XCTAssertEqual(try InstinctChatClient.decodeThread(body).appReplyLinks, first.appReplyLinks)
    }

    func testReplyLinkSessionDropsDelayedCompletionAcrossSameOriginRebindResetAndReopen() throws {
        let body = Data("""
        {"epoch":"test","items":[],"app_reply_links":{"revision":"relay-revision","edges":[
         {"child_id":"22222222-2222-4222-8222-222222222222","parent_id":"11111111-1111-4111-8111-111111111111","parent_kind":"message_id"}]}}
        """.utf8)
        let page = try InstinctChatClient.decodeThread(body)
        var session = AppReplyLinkSession()
        session.bind("same-origin-generation-one")
        let oldRequest = session.generation
        session.accept(page, requestedAt: oldRequest, currentPairing: "same-origin-generation-one")
        XCTAssertEqual(session.visibleEdges(pairing: "same-origin-generation-one", revision: "relay-revision").count, 1)
        // An old response lands after local unpair, then another after a same-origin re-pair.
        session.accept(page, requestedAt: oldRequest, currentPairing: nil)
        XCTAssertTrue(session.visibleEdges(pairing: nil, revision: "relay-revision").isEmpty)
        session.bind("same-origin-generation-two")
        let newRequest = session.generation
        session.accept(page, requestedAt: oldRequest, currentPairing: "same-origin-generation-two")
        XCTAssertTrue(session.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").isEmpty)
        session.accept(page, requestedAt: newRequest, currentPairing: "same-origin-generation-two")
        XCTAssertEqual(session.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").count, 1)
        let reset = ThreadPage(items: [], reset: true, epoch: "test", appReplyLinks: page.appReplyLinks)
        session.accept(reset, requestedAt: newRequest, currentPairing: "same-origin-generation-two")
        XCTAssertTrue(session.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").isEmpty)
        session.accept(page, requestedAt: newRequest, currentPairing: "same-origin-generation-two")
        XCTAssertTrue(session.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").isEmpty)
        let freshRequest = session.generation
        session.accept(page, requestedAt: freshRequest, currentPairing: "same-origin-generation-two")
        XCTAssertEqual(session.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").count, 1)
        session.accept(ThreadPage(items: [], epoch: "test"), requestedAt: freshRequest,
                       currentPairing: "same-origin-generation-two")
        XCTAssertTrue(session.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").isEmpty)
        session.accept(page, requestedAt: freshRequest, currentPairing: "same-origin-generation-two")
        XCTAssertTrue(session.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").isEmpty)
        var reopened = AppReplyLinkSession()
        reopened.bind("same-origin-generation-two")
        XCTAssertTrue(reopened.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").isEmpty)
        reopened.accept(page, requestedAt: reopened.generation, currentPairing: "same-origin-generation-two")
        XCTAssertEqual(reopened.visibleEdges(pairing: "same-origin-generation-two", revision: "relay-revision").count, 1)
    }

    func testGreetingAndPollingNeverSubmitWork() throws {
        let id = UUID()
        let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)
        for text in ["Hello?", nil] {
            let request = try client.request(id: id, text: text)
            XCTAssertEqual(request.url?.absoluteString, "https://mac.test:10000/v1/chat")
            let json = try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(request.httpBody)) as? [String:Any])
            XCTAssertEqual(json["wait_ms"] as? Int, text == nil ? 6000 : nil)
            XCTAssertEqual(json["op"] as? String, text == nil ? "status" : "send")
            XCTAssertEqual(json["lane"] as? String, "instinct")
            XCTAssertEqual(json["text"] as? String, text)
            XCTAssertEqual(json["id"] as? String, id.uuidString.lowercased())
            XCTAssertNil(json["kind"])
            XCTAssertNil(json["host"])
        }
        let custom = try client.request(id: id, text: "Morning", lane: "review", revision: "snapshot")
        let customBody = try JSONDecoder().decode([String:String].self, from: XCTUnwrap(custom.httpBody))
        XCTAssertEqual(customBody["revision"], "snapshot")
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
        XCTAssertNil(legacyTurn.messageID)
        XCTAssertNil(legacyTurn.replyID)
        let mediaTurn = try JSONSerialization.data(withJSONObject: ["id":id.uuidString,"text":"Hello?","reply":"Hi","state":"replied","lane":"review","media":[["id":"pic-1","kind":"image","label":"after"]],"message_id":"out-1","reply_id":"in-2"])
        let decoded = try InstinctChatClient.decode(mediaTurn, id: id, text: "Hello?", lane: "review")
        XCTAssertEqual(decoded.media, [ChatMedia(id: "pic-1", kind: "image", label: "after")])
        XCTAssertEqual(decoded.messageID, "out-1")
        XCTAssertEqual(decoded.replyID, "in-2")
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
        XCTAssertNil(lanes[0].attachments)
        XCTAssertNil(lanes[0].multipleAttachments)
        XCTAssertNil(lanes[0].attachmentKinds)
        XCTAssertNil(lanes[0].threadedReplies)
        let attachmentLaneData = try JSONSerialization.data(withJSONObject: ["lanes":[
            ["id":"vision","name":"Vision","kind":"assistant","online":true,
             "attachments":true,"multiple_attachments":false,"threaded_replies":false]
        ]])
        let attachmentLane = try XCTUnwrap(InstinctChatClient.decodeLanes(attachmentLaneData).first)
        XCTAssertEqual(attachmentLane.attachments, true)
        XCTAssertEqual(attachmentLane.multipleAttachments, false)
        XCTAssertEqual(attachmentLane.threadedReplies, false)
        let multiUploadLaneData = try JSONSerialization.data(withJSONObject: ["lanes":[
            ["id":"mac","name":"Mac","kind":"https","online":true,
             "attachments":true,"multiple_attachments":true,
             "attachment_kinds":["image","video","file"],
             "threaded_replies":true,"revision":"r1"]
        ]])
        let multiUploadLane = try XCTUnwrap(InstinctChatClient.decodeLanes(multiUploadLaneData).first)
        XCTAssertTrue(multiUploadLane.multipleAttachments == true)
        XCTAssertEqual(multiUploadLane.attachmentKinds, ["image", "video", "file"])
        XCTAssertEqual(multiUploadLane.revision, "r1")
        XCTAssertTrue(multiUploadLane.threadedReplies == true)
        let badKinds = try JSONSerialization.data(withJSONObject: ["lanes":[
            ["id":"mac","name":"Mac","kind":"https","online":true,
             "attachment_kinds":["image","script"]]
        ]])
        XCTAssertThrowsError(try InstinctChatClient.decodeLanes(badKinds))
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

        let file = ChatMedia(id: "notes", kind: "file")
        let fileBody = try XCTUnwrap(client.mediaRequest(lane: "review", id: id, attachment: file).httpBody)
        XCTAssertEqual(try JSONDecoder().decode([String:String].self, from: fileBody)["lane"], "review")
        let notes = Data("Synthetic notes".utf8)
        XCTAssertEqual(try InstinctChatClient.validateMediaResponse(notes, contentType: "application/octet-stream", contentLength: notes.count, kind: "file"), notes)
        XCTAssertThrowsError(try InstinctChatClient.validateMediaResponse(notes, contentType: "text/html", contentLength: notes.count, kind: "file"))
        let bytes = Data([0x89, 0x50, 0x4e, 0x47])
        XCTAssertEqual(try InstinctChatClient.validateMediaResponse(bytes, contentType: "image/png; charset=binary", contentLength: bytes.count, kind: "image"), bytes)
        XCTAssertThrowsError(try InstinctChatClient.validateMediaResponse(bytes, contentType: "video/mp4", contentLength: bytes.count, kind: "image"))
        XCTAssertThrowsError(try InstinctChatClient.validateMediaResponse(Data(), contentType: "image/png", contentLength: 0, kind: "image"))
        XCTAssertThrowsError(try InstinctChatClient.validateMediaResponse(bytes, contentType: "image/png", contentLength: InstinctChatClient.maxMediaBytes + 1, kind: "image"))
        XCTAssertThrowsError(try InstinctChatClient.validateStatus(503)) { error in
            XCTAssertEqual(error as? InstinctClientError, .server(503))
        }
    }

    func testOutboundAttachmentEncodingAndValidation() throws {
        let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)
        let id = UUID()
        let bytes = Data([0, 1, 2, 253, 254, 255])
        let upload = ChatUpload(name: "drawing.png", kind: "image", data: bytes)
        let request = try client.request(id: id, text: "", lane: "review", attachment: upload)
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(request.httpBody)) as? [String:Any])
        XCTAssertEqual(body["op"] as? String, "send")
        XCTAssertEqual(body["id"] as? String, id.uuidString.lowercased())
        XCTAssertEqual(body["lane"] as? String, "review")
        XCTAssertEqual(body["text"] as? String, "")
        let encodedAttachment = try XCTUnwrap(body["attachment"] as? [String:String])
        XCTAssertEqual(encodedAttachment["name"], "drawing.png")
        XCTAssertEqual(encodedAttachment["kind"], "image")
        XCTAssertEqual(encodedAttachment["data"], bytes.base64EncodedString())

        XCTAssertThrowsError(try client.request(id: id, text: ""))
        XCTAssertThrowsError(try client.request(id: id, text: nil, attachment: upload))
        XCTAssertThrowsError(try client.request(id: id, text: "photo", attachment: ChatUpload(name: "../secret.png", kind: "image", data: bytes)))
        XCTAssertThrowsError(try client.request(id: id, text: "photo", attachment: ChatUpload(name: "safe.bin", kind: "audio", data: bytes)))
        XCTAssertThrowsError(try client.request(id: id, text: "photo", attachment: ChatUpload(name: "safe.bin", kind: "file", data: Data())))
        XCTAssertThrowsError(try client.request(id: id, text: "photo", attachment: ChatUpload(name: "large.bin", kind: "file", data: Data(repeating: 0, count: InstinctChatClient.maxMediaBytes + 1))))
    }

    func testNegotiatedAttachmentCapsAndOrderedTwentyItemRequest() throws {
        func cap(_ kind: String, _ max: Int? = nil, _ multiple: Bool = true) -> Int {
            ChatLane(id: "fixture", name: "Fixture", kind: kind, online: true,
                     attachments: true, multipleAttachments: multiple, maxAttachments: max).attachmentLimit
        }
        XCTAssertEqual(cap("https", 20), 20)
        XCTAssertEqual(cap("https"), 10)
        XCTAssertEqual(cap("https", 21), 1)
        XCTAssertEqual(cap("https", 20, false), 1)
        XCTAssertEqual(cap("imessage", 20), 1)
        XCTAssertEqual(cap("dot", 20), 10)
        let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)
        let images = (0..<21).map { ChatUpload(name: "frame-\($0).png", kind: "image", data: Data([$0 == 0 ? 0 : 1])) }
        let firstTwenty = Array(images.prefix(20))
        let request = try client.request(id: UUID(), text: "fixture", lane: "fixture", attachments: firstTwenty)
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(request.httpBody)) as? [String: Any])
        XCTAssertEqual((body["attachments"] as? [[String: String]])?.compactMap { $0["name"] }, firstTwenty.map(\.name))
        XCTAssertThrowsError(try client.request(id: UUID(), text: "fixture", lane: "fixture", attachments: images))
    }

    func testNearLimitBatchFitsTheRelayWireEnvelope() throws {
        let client = InstinctChatClient(endpoint: URL(string: "https://relay.invalid")!)
        let maxBytes = 32 * 1024 * 1024
        let relayWireCeiling = 4 * ((maxBytes + 2) / 3) + 65_536
        let part = ChatUpload(name: "slashes.png", kind: "image",
                              data: Data(repeating: 0xff, count: maxBytes / 2))
        let request = try client.request(id: UUID(), text: "Compare these", lane: "fixture", attachments: [part, part])
        let encodedSize = try XCTUnwrap(request.httpBody).count
        XCTAssertLessThanOrEqual(encodedSize, relayWireCeiling, "The full decoded budget must fit the relay envelope even for slash-heavy Base64")
        let tooMuch = ChatUpload(name: "excess.png", kind: "image", data: Data([1]))
        XCTAssertThrowsError(try client.request(id: UUID(), text: "Compare these", lane: "fixture", attachments: [part, part, tooMuch]))
    }

    func testMixedMultiUploadEncodingAndLimits() throws {
        let client = InstinctChatClient(endpoint: URL(string: "https://mac.test:10000")!)
        let id = UUID()
        let uploads = [
            ChatUpload(name: "note.txt", kind: "file", data: Data("notes".utf8)),
            ChatUpload(name: "photo.png", kind: "image", data: Data([0, 1, 2])),
            ChatUpload(name: "clip.mov", kind: "video", data: Data([3, 4, 5])),
        ]
        let target = ChatReplyTarget(lane: "review", kind: "reply_id", id: "original-reply")
        let request = try client.request(
            id: id,
            text: "context",
            lane: "review",
            attachments: uploads,
            revision: "candidate-1",
            replyTo: target
        )
        let body = try XCTUnwrap(
            JSONSerialization.jsonObject(with: XCTUnwrap(request.httpBody)) as? [String: Any]
        )
        XCTAssertEqual(body["op"] as? String, "send")
        XCTAssertEqual(body["id"] as? String, id.uuidString.lowercased())
        XCTAssertEqual(body["lane"] as? String, "review")
        XCTAssertEqual(body["text"] as? String, "context")
        XCTAssertEqual(body["revision"] as? String, "candidate-1")
        XCTAssertEqual(
            body["reply_to"] as? [String: String],
            ["lane": "review", "kind": "reply_id", "id": "original-reply"]
        )
        XCTAssertNil(body["attachment"])
        let encoded = try XCTUnwrap(body["attachments"] as? [[String: String]])
        XCTAssertEqual(encoded.count, uploads.count)
        XCTAssertEqual(encoded.map { $0["name"] ?? "" }, uploads.map(\.name))
        XCTAssertEqual(encoded.map { $0["kind"] ?? "" }, uploads.map(\.kind))
        XCTAssertEqual(encoded.map { $0["data"] ?? "" }, uploads.map { $0.data.base64EncodedString() })

        let arraySingle = try client.request(id: id, text: "", attachments: [uploads[0]])
        let singleBody = try XCTUnwrap(
            JSONSerialization.jsonObject(with: XCTUnwrap(arraySingle.httpBody)) as? [String: Any]
        )
        XCTAssertNotNil(singleBody["attachment"])
        XCTAssertNil(singleBody["attachments"])

        let messageTargetRequest = try client.request(
            id: id,
            text: "follow-up",
            lane: "review",
            attachments: [],
            replyTo: ChatReplyTarget(lane: "review", kind: "message_id", id: "outgoing-message")
        )
        let messageTargetBody = try XCTUnwrap(
            JSONSerialization.jsonObject(with: XCTUnwrap(messageTargetRequest.httpBody)) as? [String: Any]
        )
        XCTAssertEqual(
            messageTargetBody["reply_to"] as? [String: String],
            ["lane": "review", "kind": "message_id", "id": "outgoing-message"]
        )

        let ten = try client.request(id: id, text: "batch", attachments: Array(repeating: uploads[0], count: 10))
        let tenBody = try XCTUnwrap(
            JSONSerialization.jsonObject(with: XCTUnwrap(ten.httpBody)) as? [String: Any]
        )
        XCTAssertEqual((tenBody["attachments"] as? [[String: String]])?.count, 10)
        XCTAssertThrowsError(
            try client.request(id: id, text: "batch", attachments: Array(repeating: uploads[0], count: 21))
        )
        XCTAssertThrowsError(try client.request(id: id, text: "", attachments: []))
        XCTAssertThrowsError(try client.request(id: id, text: nil, attachments: uploads))
        XCTAssertThrowsError(
            try client.request(
                id: id,
                text: "reply",
                lane: "review",
                attachments: [],
                replyTo: ChatReplyTarget(lane: "mac", kind: "reply_id", id: "target")
            )
        )
        XCTAssertThrowsError(
            try client.request(
                id: id,
                text: "reply",
                lane: "review",
                attachments: [],
                replyTo: ChatReplyTarget(lane: "review", kind: "unknown", id: "target")
            )
        )
        XCTAssertThrowsError(
            try client.request(
                id: id,
                text: nil,
                lane: "review",
                replyTo: ChatReplyTarget(lane: "review", kind: "message_id", id: "target")
            )
        )
        XCTAssertThrowsError(
            try client.request(id: id, text: "batch", attachments: [
                ChatUpload(name: "large-a.bin", kind: "file", data: Data(repeating: 0, count: InstinctChatClient.maxMediaBytes / 2 + 1)),
                ChatUpload(name: "large-b.bin", kind: "file", data: Data(repeating: 0, count: InstinctChatClient.maxMediaBytes / 2 + 1)),
            ])
        )
    }

    func testOnlyMatchingNotSent503MarksSendAsUnsent() throws {
        let id = UUID()
        let matching = try JSONSerialization.data(withJSONObject: ["not_sent":true, "id":id.uuidString.lowercased(), "lane":"review"])
        XCTAssertThrowsError(try InstinctChatClient.validateSendStatus(503, data: matching, id: id, lane: "review")) { error in
            XCTAssertEqual(error as? InstinctClientError, .notSent)
        }
        let mismatchedLane = try JSONSerialization.data(withJSONObject: ["not_sent":true, "id":id.uuidString.lowercased(), "lane":"instinct"])
        XCTAssertThrowsError(try InstinctChatClient.validateSendStatus(503, data: mismatchedLane, id: id, lane: "review")) { error in
            XCTAssertEqual(error as? InstinctClientError, .server(503))
        }
        let mismatchedID = try JSONSerialization.data(withJSONObject: ["not_sent":true, "id":UUID().uuidString.lowercased(), "lane":"review"])
        XCTAssertThrowsError(try InstinctChatClient.validateSendStatus(503, data: mismatchedID, id: id, lane: "review")) { error in
            XCTAssertEqual(error as? InstinctClientError, .server(503))
        }
        let generic = try JSONSerialization.data(withJSONObject: ["error":"offline"])
        XCTAssertThrowsError(try InstinctChatClient.validateSendStatus(503, data: generic, id: id, lane: "review")) { error in
            XCTAssertEqual(error as? InstinctClientError, .server(503))
        }
        XCTAssertThrowsError(try InstinctChatClient.validateSendStatus(409, data: matching, id: id, lane: "review")) { error in
            XCTAssertEqual(error as? InstinctClientError, .server(409))
        }
        XCTAssertNoThrow(try InstinctChatClient.validateSendStatus(200, data: Data(), id: id, lane: "review"))
    }

    func testConcurrentSendAndTransientStatusErrorStillReachReply() async throws {
        let id = UUID()
        func turn(_ state: String, reply: String? = nil) -> ChatTurn {
            ChatTurn(id: id, text: "Synthetic", reply: reply, state: state, lane: "instinct",
                     media: nil, messageID: nil, replyID: nil)
        }
        // Replies to status checks in order: a transient error, a stale "uncertain" snapshot from
        // the concurrent send, a normal pending answer, a second error, then the reply.
        let script = StatusScript([nil, turn("uncertain"), turn("pending"), nil, turn("replied", reply: "Done")])
        let pause = SleepLog()
        var start = ChatTurnTracker()
        start.apply(turn("pending"))
        let final = await ChatTurnTracker.settle(
            start,
            status: { try await script.next() },
            sleep: { try await pause.record($0) },
            base: 0.5,
            maximum: 8
        )
        XCTAssertEqual(final.phase, .replied)
        XCTAssertEqual(final.reply, "Done")
        let delays = await pause.delays
        XCTAssertEqual(delays, [0.5, 1.0, 0.5, 0.5, 1.0])
        var failedSend = ChatTurnTracker()
        failedSend.sendFailed()
        XCTAssertEqual(failedSend.phase, .uncertain)
        failedSend.apply(turn("pending"))
        XCTAssertEqual(failedSend.phase, .waiting)
        failedSend.sendFailed()
        XCTAssertEqual(failedSend.phase, .waiting)
    }
}

private actor StatusScript {
    private var answers: [ChatTurn?]
    init(_ answers: [ChatTurn?]) { self.answers = answers }
    func next() throws -> ChatTurn {
        guard !answers.isEmpty, let answer = answers.removeFirst() else { throw URLError(.timedOut) }
        return answer
    }
}

private actor SleepLog {
    private(set) var delays: [Double] = []
    func record(_ delay: Double) throws {
        delays.append(delay)
        if delays.count > 20 { throw CancellationError() }
    }
}

extension InstinctChatTests {
    func testSavedHistoryDecodesRemovedRowsWithoutRetainingBodies() throws {
        let raw = Data(#"{"revision":"paired","snapshot":"s1","entries":[{"id":"00000000-0000-0000-0000-000000000001","accepted_at":5,"parent_id":null,"parent_kind":null,"state":"removed","text":"stale body"}],"next":null}"#.utf8)
        let page = try JSONDecoder().decode(SavedHistoryPage.self, from: raw)
        var assembly = SavedHistoryAssembly(revision: "paired")
        XCTAssertNil(try assembly.add(page))
        XCTAssertEqual(assembly.complete?.count, 1)
        XCTAssertNil(assembly.complete?.first?.text)
        XCTAssertThrowsError(try assembly.add(page))
    }

    func testSavedHistoryRejectsInvalidatedChunksAndSortsExactAnswerGroups() throws {
        let id = UUID(uuidString: "00000000-0000-0000-0000-000000000001")!
        let child = UUID(uuidString: "00000000-0000-0000-0000-000000000002")!
        let one = SavedHistoryEntry(id: id, acceptedAt: 10, text: "same")
        let two = SavedHistoryEntry(id: child, acceptedAt: 5, parentID: id, parentKind: .answer, text: "same")
        let first = SavedHistoryPage(revision: "paired", snapshot: "s1", entries: [two], next: "cursor")
        let different = SavedHistoryPage(revision: "paired", snapshot: "s2", entries: [one], next: nil)
        var assembly = SavedHistoryAssembly(revision: "paired")
        XCTAssertEqual(try assembly.add(first), "cursor")
        XCTAssertNil(assembly.complete)
        XCTAssertThrowsError(try assembly.add(different))
        XCTAssertNil(assembly.complete)
        XCTAssertEqual(SavedHistoryAssembly.rows([two, one]).map(\.entry.id), [id, child])
        XCTAssertEqual(SavedHistoryAssembly.rows([two, one]).map(\.depth), [0, 1])
        XCTAssertEqual(SavedHistoryAssembly.rows([two, one]).last?.entry.parentKind, .answer)
    }
}

extension InstinctChatTests {
    /// Opt-in integration; only the disposable relay created by the edge harness is used.
    func testSyntheticLoopbackLargeSavedHistoryAndFinalRemoval() async throws {
        guard let rawPort = ProcessInfo.processInfo.environment["MAIRON_APP_HISTORY_FIXTURE_PORT"],
              let port = UInt16(rawPort), port > 1024,
              let endpoint = URL(string: "http://127.0.0.1:\(port)/v1/chat")
        else { throw XCTSkip("Requires the private synthetic app-history relay harness") }
        struct Wire {
            let endpoint: URL
            func post(_ body: [String: String]) async throws -> (Data, Int) {
                var request = URLRequest(url: endpoint, timeoutInterval: 20)
                request.httpMethod = "POST"
                request.setValue("application/json", forHTTPHeaderField: "Content-Type")
                request.setValue("Bearer test-token-that-is-at-least-thirty-two-characters", forHTTPHeaderField: "Authorization")
                request.httpBody = try JSONEncoder().encode(body)
                let (data, result) = try await URLSession.shared.data(for: request)
                guard let response = result as? HTTPURLResponse, response.url == endpoint else { throw URLError(.badServerResponse) }
                return (data, response.statusCode)
            }
        }
        let wire = Wire(endpoint: endpoint)
        let (lanesData, lanesStatus) = try await wire.post(["op": "lanes"])
        XCTAssertEqual(lanesStatus, 200)
        let lane = try XCTUnwrap(try InstinctChatClient.decodeLanes(lanesData).first(where: { $0.id == "instinct" }))
        let revision = try XCTUnwrap(lane.revision)
        let base = ["lane": "instinct", "revision": revision, "op": "app_history"]
        func recover() async throws -> ([SavedHistoryEntry], Int, Int, String?) {
            var assembly = SavedHistoryAssembly(revision: revision), cursor: String?, first: String?
            var total = 0, pages = 0
            repeat {
                var request = base
                if let cursor { request["cursor"] = cursor }
                let (data, status) = try await wire.post(request)
                XCTAssertEqual(status, 200)
                XCTAssertLessThanOrEqual(data.count, 1536 * 1024)
                let page = try JSONDecoder().decode(SavedHistoryPage.self, from: data)
                cursor = try assembly.add(page)
                if pages == 0 { first = cursor }
                pages += 1; total += data.count
            } while cursor != nil
            return (try XCTUnwrap(assembly.complete), total, pages, first)
        }
        let (before, bytes, pages, first) = try await recover()
        XCTAssertGreaterThan(bytes, 4 * 1024 * 1024)
        XCTAssertGreaterThan(pages, 2)
        let final = try XCTUnwrap(before.last)
        XCTAssertTrue(final.text?.hasPrefix("Must not appear after cancellation") == true)
        var remove = base
        remove["op"] = "app_remove"; remove["id"] = final.id.uuidString.lowercased()
        let (removal, removedStatus) = try await wire.post(remove)
        XCTAssertEqual(removedStatus, 200)
        XCTAssertEqual(try JSONDecoder().decode(SavedHistoryReceipt.self, from: removal).state, "removed")
        var stale = base; stale["cursor"] = try XCTUnwrap(first)
        let (_, staleStatus) = try await wire.post(stale)
        XCTAssertEqual(staleStatus, 409)
        let (after, _, _, _) = try await recover()
        XCTAssertEqual(before.count, after.count)
        XCTAssertEqual(after.last?.id, final.id)
        XCTAssertEqual(after.last?.state, .removed)
        XCTAssertNil(after.last?.text)
        XCTAssertNil(after.last?.answer)
        XCTAssertEqual(after.dropLast(), before.dropLast())
        print("Swift synthetic actual relay: \(pages) chunks, \(bytes) encoded bytes, final marker after removal, stale cursor rejected.")
    }

    func testForegroundSendKeyboardPolicyRequiresAcknowledgementAndCurrentComposer() {
        XCTAssertEqual(ForegroundChatSendDecision.effect(confirmation: .accepted, ownsComposer: true), .dismiss)
        XCTAssertEqual(ForegroundChatSendDecision.effect(confirmation: .notSent, ownsComposer: true), .restore)
        XCTAssertEqual(ForegroundChatSendDecision.effect(confirmation: .uncertain, ownsComposer: true), .unchanged)
        XCTAssertEqual(ForegroundChatSendDecision.effect(confirmation: .accepted, ownsComposer: false), .unchanged)
        XCTAssertEqual(ForegroundChatSendDecision.effect(confirmation: .notSent, ownsComposer: false), .unchanged)
    }
}


final class ReceivedAttachmentNameTests: XCTestCase {
    func testDecodesWireMetadataAndPreservesUsefulFilename() throws {
        let wire = Data(#"{"id":"fake-token","kind":"file","name":"review.md","mime":"text/markdown; charset=utf-8","size":9}"#.utf8)
        let item = try JSONDecoder().decode(ThreadItemAttachment.self, from: wire)
        let media = ChatMedia(threadAttachment: item)
        XCTAssertEqual(media.id, "fake-token")
        XCTAssertEqual(media.displayFilename, "review.md")
        XCTAssertEqual(media.previewFilename, "review.md")
        XCTAssertEqual(ChatMedia(id: "two", kind: "file", name: "proof.zip", mime: "application/zip").previewFilename, "proof.zip")
    }

    func testLocalFilenameIsOnlyOneComponentAndUnexpectedFormatsStayInert() {
        let file = ChatMedia(id: "1", kind: "file", name: "some/other\\review\u{202E}.command", mime: "text/plain")
        XCTAssertEqual(file.displayFilename, "review.command")
        XCTAssertEqual(file.previewFilename, "review.bin")
        XCTAssertEqual(ChatMedia(id: "2", kind: "file", name: "report.pdf", mime: "text/html").previewFilename, "report.bin")
        XCTAssertEqual(ChatMedia(id: "3", kind: "file", name: "../..").previewFilename, "Attachment.bin")
        XCTAssertEqual(ChatMedia(id: "4", kind: "file", name: "report.txt", mime: "application/octet-stream").previewFilename, "report.txt")
    }

    func testPreviewUsesGeneratedASCIILeafWhileTilePreservesUnicode() {
        let native = ChatMedia(id: "1", kind: "file", name: "résumé.md", mime: "text/markdown")
        XCTAssertEqual(native.displayFilename, "résumé.md")
        XCTAssertEqual(native.previewFilename, "Attachment.md")
        let archive = ChatMedia(id: "2", kind: "file", name: "Quarterly.2026.zip", mime: "application/zip")
        XCTAssertEqual(archive.displayFilename, "Quarterly.2026.zip")
        XCTAssertEqual(archive.previewFilename, "Attachment.zip")
        let text = ChatMedia(id: "3", kind: "file", name: "Team notes.txt", mime: "text/plain")
        XCTAssertEqual(text.previewFilename, "Team notes.txt")
        let root = URL(fileURLWithPath: "/tmp/preview-fixture", isDirectory: true)
        for media in [native, archive, text] {
            let file = root.appending(component: media.previewFilename)
            XCTAssertEqual(file.deletingLastPathComponent(), root)
            XCTAssertEqual(file.lastPathComponent, media.previewFilename)
        }
    }

    func testStoredTurnWithoutOptionalMetadataStillDecodes() throws {
        let old = Data(#"{"id":"old-media","kind":"file"}"#.utf8)
        let media = try JSONDecoder().decode(ChatMedia.self, from: old)
        XCTAssertEqual(media.displayFilename, "Attachment")
        XCTAssertEqual(media.previewFilename, "Attachment.bin")
    }
}
