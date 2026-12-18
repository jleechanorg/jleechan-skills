import Foundation
import MaironCore
import SwiftUI
#if os(iOS)
import UIKit
#elseif os(macOS)
import AppKit
#endif

// Keep links as distinct native controls, including for accessibility activation.
private struct ChatLinkFlow: Layout {
    private func plan(_ proposal: ProposedViewSize, _ views: Subviews) -> (CGSize, [(CGRect, ProposedViewSize)]) {
        let limit = proposal.width ?? .greatestFiniteMagnitude
        var x: CGFloat = 0, y: CGFloat = 0, row: CGFloat = 0, width: CGFloat = 0
        var positions: [(CGRect, ProposedViewSize)] = []
        for view in views {
            var size = view.sizeThatFits(.unspecified)
            if size.width > limit { size = view.sizeThatFits(ProposedViewSize(width: limit, height: nil)) }
            if x > 0 && x + size.width > limit { y += row; x = 0; row = 0 }
            let proposed = ProposedViewSize(width: size.width, height: size.height)
            positions.append((CGRect(origin: CGPoint(x: x, y: y), size: size), proposed))
            x += size.width
            row = max(row, size.height)
            width = max(width, x)
        }
        return (CGSize(width: width, height: y + row), positions)
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        plan(proposal, subviews).0
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let positions = plan(ProposedViewSize(width: proposal.width ?? bounds.width, height: nil), subviews).1
        for (view, position) in zip(subviews, positions) {
            view.place(at: CGPoint(x: bounds.minX + position.0.minX, y: bounds.minY + position.0.minY),
                       anchor: .topLeading, proposal: position.1)
        }
    }
}

struct ChatLinkedMessage: View {
    let message: String

    var body: some View {
        let lines = message.components(separatedBy: .newlines)
        let hasLinks = ChatLinks.formatted(message).runs.contains { $0.link != nil }
        if !hasLinks {
            Text(message).textSelection(.enabled)
        } else {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(lines.indices, id: \.self) { index in
                    line(lines[index])
                }
            }
            .accessibilityElement(children: .contain)
            .contextMenu {
                Button("Copy message", systemImage: "doc.on.doc", action: copyMessage)
            }
            .accessibilityAction(named: Text("Copy message")) { copyMessage() }
        }
    }

    private func copyMessage() {
        #if os(iOS)
        UIPasteboard.general.string = message
        #elseif os(macOS)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(message, forType: .string)
        #endif
    }

    @ViewBuilder private func line(_ text: String) -> some View {
        let formatted = ChatLinks.formatted(text)
        if formatted.runs.allSatisfy({ $0.link == nil }) {
            Text(text.isEmpty ? " " : text).textSelection(.enabled)
        } else {
            let parts = formatted.runs.flatMap { run -> [(String, URL?)] in
                let text = String(formatted[run.range].characters)
                if let link = run.link { return [(text, link)] }
                // Break at whitespace without dropping the original punctuation or spaces.
                var parts: [(String, URL?)] = []
                var current = ""
                for character in text {
                    current.append(character)
                    if character.isWhitespace { parts.append((current, nil)); current = "" }
                }
                if !current.isEmpty { parts.append((current, nil)) }
                return parts
            }
            ChatLinkFlow {
                ForEach(parts.indices, id: \.self) { index in
                    let (label, url) = parts[index]
                    if let url {
                        Link(destination: url) { Text(label).underline() }
                            .buttonStyle(.plain)
                            .accessibilityAddTraits(.isLink)
                    } else {
                        Text(label).textSelection(.enabled)
                    }
                }
            }
            .accessibilityElement(children: .contain)
        }
    }
}

private enum LaneDelivery: String, Codable {
    case queued
    case sending
    case waiting
    case replied
    case uncertain
    case failed
    case handedOff
}

private enum LaneStatusCheck {
    case replied
    case pending
    case failed
}

private struct LegacyChatLine: Codable, Identifiable {
    let id: UUID
    let turnID: UUID
    let isUser: Bool
    let text: String
    let pending: Bool
}

private struct ReplyDraft: Codable {
    let target: ChatReplyTarget
    let label: String
    let revision: String?
}

private struct LaneMessage: Codable, Identifiable {
    let id: UUID
    let laneID: String
    var text: String
    let createdAt: Date
    var delivery: LaneDelivery
    var reply: String?
    var replyMedia: [ChatMedia]
    var statusNote: String?
    var attachment: ThreadAttachment? = nil
    var revision: String? = nil
    // Keep the original single-item field readable across upgrades.
    var additionalAttachments: [ThreadAttachment]? = nil
    var messageID: String?
    var replyID: String?
    var inReplyTo: ReplyDraft?
    var outgoingRetracted: Bool? = nil
    var hasCachedAnswer: Bool { reply?.isEmpty == false || !replyMedia.isEmpty }
    var files: [ThreadAttachment] { (attachment.map { [$0] } ?? []) + (additionalAttachments ?? []) }
    var fileSummary: String { files.count > 1 ? "\(files.count) attachments" : attachment?.name ?? "Attachment" }
}

/// A native chat surface backed only by destinations returned from the paired host.
struct LaneThreads: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.openURL) private var systemOpenURL
    @State private var fixtureOpenReceipt: String?
    @State private var client: InstinctChatClient?
    @State private var lanes: [ChatLane] = []
    @State private var selectedLaneID = "instinct"
    @State private var showSavedHistory = false
    @State private var savedHistoryRefresh = 0
    @State private var messagesByLane: [String: [LaneMessage]] = [:]
    @State private var attachmentsByDraftKey: [String: [ThreadAttachment]] = [:]
    @State private var uploadNoticeByLane: [String: String] = [:]
    @State private var draft = ""
    @State private var liveDraftScope: String?
    @State private var replyDraft: ReplyDraft?
    private var replyKey: String { ThreadAttachmentStore.metadataKey(scope: selectedScope, purpose: "reply") }
    private func selectReply(_ value: ReplyDraft?) {
        replyDraft = value
        UserDefaults.standard.set(value.flatMap { try? JSONEncoder().encode($0) }, forKey: replyKey)
    }

    @ViewBuilder private func replyButton(_ message: LaneMessage, incoming: Bool) -> some View {
        if let id = incoming ? message.replyID : message.messageID,
           let lane = selectedLane, lane.threadedReplies == true,
           message.revision == lane.revision, !id.isEmpty,
           canSelectReply(message, incoming: incoming, id: id, lane: lane) {
            Button {
                beginReply(message, incoming: incoming, id: id, lane: lane)
            } label: {
                Label("Reply", systemImage: "arrowshape.turn.up.left").font(.caption)
            }
            .accessibilityIdentifier(incoming ? "reply-incoming" : "reply-outgoing")
        }
    }
    @State private var refreshing = false
    @State private var sendingIDs = Set<UUID>()
    @State private var importing = Set<AttachmentScope>()
    @State private var attachmentTasks: [UUID: Task<Void, Never>] = [:]
    @State private var dispatchedAttachmentIDs = Set<UUID>()
    @State private var chooseLane = false
    @State private var showWebShortcuts = false
    @State private var connectionStatus = "Connecting to your assistants…"
    @State private var origin = ""
    @State private var polling = Set<UUID>()
    @State private var threadStore = ThreadStore()
    @State private var threadStoreGeneration: UInt64 = 0
    @AppStorage("instinctChatPairingNonce") private var observedPairingNonce = ""
    @State private var replyLinkSession = AppReplyLinkSession()
    @State private var threadLoadedKey: String?
    @State private var launchPairing: String?
    @State private var laneDiscovery = ConversationLaneDiscovery()
    @State private var startupScope: ConversationStartupScope?
    @State private var threadSyncFailing = false
    @State private var readerAnchor = ReaderAnchor()
    @State private var ownSendTick = 0
    @State private var restoreTick = 0
    @State private var earlierNavigationTick = 0
    @State private var earlierIntentGeneration: UInt64 = 0
    @State private var earlierVisitGeneration: UInt64 = 0
    @State private var threadLoadingEarlier = false
    @State private var threadNotice: String?
    @State private var threadLastSync: Date?
    /// Which thread sync session may still settle reply-edge answers (see SyncSessionFence).
    @State private var edgeFence = SyncSessionFence()
    @AppStorage("instinctMessagesContact") private var instinctContact = ""
    @FocusState private var composerFocused: Bool
    @AppStorage("instinctChatPairingNonce") private var composerPairingNonce = ""
    @State private var foregroundSubmission: ForegroundSubmission?

    private struct ForegroundSubmission {
        let id: UUID
        let origin: String
        let lane: String
        let revision: String?
        let pairing: String
        let originalText: String
    }

    private static var uiSavedHistorySession: String? {
        #if MAIRON_UI_TEST_FIXTURES
        let env = ProcessInfo.processInfo.environment
        if env["MAIRON_UI_FIXTURE_LANES"] != nil, let id = env["MAIRON_UI_SAVED_HISTORY"], UUID(uuidString: id) != nil { return id }
        #endif
        return nil
    }

    /// UI-test only: fixed destinations, with no network and no delivery.
    private static var uiFixtureLanes: [ChatLane]? {
        guard ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_LANES"] != nil else { return nil }
        #if MAIRON_UI_TEST_FIXTURES
        if ProcessInfo.processInfo.environment["MAIRON_UI_ATTACHMENT_CAP_FIXTURE"] == "1" {
            return [
                ChatLane(id: "instinct", name: "Instinct", kind: "imessage", online: true,
                         attachments: true, multipleAttachments: false),
                ChatLane(id: "mac", name: "Mac orchestrator", kind: "https", online: true,
                         attachments: true, multipleAttachments: true, maxAttachments: 20, attachmentKinds: ["image"]),
            ]
        }
        #endif
        return [
            ChatLane(id: "instinct", name: "Instinct", kind: "assistant", online: true, attachments: true,
                     multipleAttachments: true, revision: uiSavedHistorySession, attachmentKinds: ["image", "video", "file"], threadedReplies: true,
                     appHistory: uiSavedHistorySession == nil ? nil : true),
            ChatLane(id: "mac", name: "Mac orchestrator", kind: "orchestrator", online: true, attachments: true,
                     multipleAttachments: false, attachmentKinds: ["image", "video", "file"]),
            ChatLane(id: "linux", name: "Linux orchestrator", kind: "orchestrator", online: false, attachments: false)
        ]
    }

    private var linkOpener: OpenURLAction {
        OpenURLAction { url in
            if Self.chatLinkFixture {
                guard ["https://example.invalid/message", "https://example.invalid/reply"].contains(url.absoluteString)
                else { return .discarded }
                fixtureOpenReceipt = url.absoluteString
                return .handled
            }
            guard url.scheme?.lowercased() == "https", url.host != nil,
                  url.user == nil, url.password == nil else { return .discarded }
            systemOpenURL(url)
            return .handled
        }
    }

    private static var chatLinkFixture: Bool {
        uiFixtureLanes != nil && ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_CHAT_LINKS"] == "1"
    }

    #if MAIRON_UI_TEST_FIXTURES
    // The indexed before fixture needs one request sequence across fetcher lookups.
    private static let uiVisitPrependRelay = UIFixtureScrollThread()
    #endif

    /// UI-test only: the whole-conversation pages come from a fixed in-process relay.
    private static var uiFixtureThread: ((ThreadRequest) async throws -> ThreadPage)? {
        guard let fixture = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_THREAD"] else { return nil }
        #if MAIRON_UI_TEST_FIXTURES
        if fixture == "mixed-local-layout" {
            return { request in
                if request.kind == .after { try await Task.sleep(for: .seconds(3)) }
                return ThreadPage(items: request.kind == .newest ? [
                    ThreadItem(guid: "fx-layout-incoming", ts: 1_010_000, text: "Independent synced row")
                ] : [], nextAfter: "v3:1:0000000000000000", epoch: "layout-fixture")
            }
        }
        if fixture == "relay-recovers" {
            let relay = UIFixtureRecoveringThread()
            return { try await relay.serve($0) }
        }
        if fixture == "scroll-away" {
            let relay = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_VISIT_PREPEND"] == nil
                ? UIFixtureScrollThread() : uiVisitPrependRelay
            return { try await relay.serve($0) }
        }
        if fixture == "relay-downgrade" {
            return { request in
                if request.kind == .after {
                    try await Task.sleep(for: .seconds(12))
                    throw InstinctClientError.threadUnsupported
                }
                return ThreadPage(items: [ThreadItem(guid: "fx-history-latest", ts: 1_800_000_000_000,
                                                     text: "Latest synced fixture reply")],
                                  nextAfter: "v3:20:0000000000000000", epoch: "downgrade-fixture")
            }
        }
        #endif
        return { UIFixtureThread.serve($0, includeLinks: Self.chatLinkFixture, includeUncertain: fixture == "uncertain") }
    }

    // Disposable, explicitly flagged XCUITest transport. It never creates a network client.
    private static var outgoingRegressionRun: String? {
        #if MAIRON_UI_TEST_FIXTURES
        guard uiFixtureLanes != nil else { return nil }
        return ProcessInfo.processInfo.environment["MAIRON_UI_OUTGOING_REGRESSION"]
        #else
        return nil
        #endif
    }
    @State private var outgoingFixtureStep = 0
    @State private var outgoingFixtureSends = 0
    #if MAIRON_UI_TEST_FIXTURES
    @State private var editorFixtureStage = 0
    private static let editorFixture = ProcessInfo.processInfo.environment["MAIRON_UI_EDITOR_REFRESH_PROOF"] == "1"

    private func prepareEditorFixture() {
        guard Self.editorFixture, Self.uiFixtureLanes != nil, selectedLaneID == "instinct", client == nil else { return }
        let rows = (0..<10).map { index in
            ThreadItem(guid: "editor-proof-\(index)", ts: 1_800_000_000_000 + index * 1000,
                       text: "Synthetic history \(index + 1). A fixed scroll reference in the conversation.")
        }
        applyThread(ThreadPage(items: rows + [
            ThreadItem(guid: "editor-proof-reference", ts: 1_800_000_011_000, text: "Viewport reference row")
        ], epoch: "editor-refresh-proof"), kind: .newest)
        editorFixtureStage = 1
    }

    private func runEditorFixtureIfReady() {
        guard Self.editorFixture, Self.uiFixtureLanes != nil, client == nil, editorFixtureStage == 1,
              draft == "Fresh live draft" else { return }
        editorFixtureStage = 2
        let key = draftKey
        Task { @MainActor in
            do { try await Task.sleep(for: .seconds(5)) } catch { return }
            guard Self.editorFixture, client == nil, draftKey == key, selectedLaneID == "instinct" else { return }
            UserDefaults.standard.set("Stale stored draft", forKey: key)
            restoreLaneMessages()
            let rows = (0..<4).map { index in
                ThreadItem(guid: "editor-proof-new-\(index)", ts: 1_800_000_012_000 + index * 1000,
                           text: "New synthetic tail update \(index + 1). This was inserted while editing.")
            }
            applyThread(ThreadPage(items: rows, epoch: "editor-refresh-proof"), kind: .after)
            editorFixtureStage = 3
        }
    }
    #endif

    private var outgoingFixtureKey: String { "fixture.outgoing.\(origin)" }
    private var outgoingFixtureText: String { "Disposable outgoing visibility fixture" }

    private func outgoingFixtureAck(_ message: LaneMessage, state: String) {
        var values: [String: Any] = ["id": message.id.uuidString, "text": message.text, "state": state, "lane": "instinct"]
        if state == "replied" {
            values["reply"] = "Disposable reply"
            if Self.outgoingRegressionRun?.contains("-reply-mixed") == true {
                values["media"] = [["id": "fx-reply-file", "kind": "file", "label": "Fixture reply attachment"]]
            }
        }
        if let json = try? JSONSerialization.data(withJSONObject: values), let turn = try? JSONDecoder().decode(ChatTurn.self, from: json) {
            apply(turn, laneID: "instinct", origin: origin)
        }
    }

    private func advanceOutgoingFixture() {
        guard Self.outgoingRegressionRun != nil,
              let raw = UserDefaults.standard.string(forKey: outgoingFixtureKey + ".uuid"),
              let id = UUID(uuidString: raw) else { return }
        outgoingFixtureStep += 1
        UserDefaults.standard.set(outgoingFixtureStep, forKey: outgoingFixtureKey + ".step")
        let mixed = Self.outgoingRegressionRun?.hasSuffix("-mixed") == true
        let canonical = ThreadItem(guid: "fx-registered-outbound", ts: 2, fromMe: true, text: outgoingFixtureText,
                                   attachments: mixed ? [ThreadItemAttachment(id: "fx-file", kind: "file", name: "fixture.txt")] : [],
                                   origin: "mairon", turn: ThreadTurnRef(id: raw, state: "replied"))
        let answer = ThreadItem(guid: "fx-registered-answer", ts: 3, text: "Disposable reply",
                                turn: ThreadTurnRef(answers: raw))
        let incoming = ThreadItem(guid: "fx-incoming-prior", ts: 4, text: "Disposable incoming before reset")
        let newer = ThreadItem(guid: "fx-incoming-newer", ts: 5, text: "Disposable incoming after resume")
        if Self.outgoingRegressionRun?.contains("-reply-mixed") == true {
            let canonicalReply = ThreadItem(guid: answer.guid, ts: answer.ts, text: answer.text,
                                            replyTo: ThreadQuote(guid: canonical.guid, excerpt: outgoingFixtureText),
                                            attachments: [ThreadItemAttachment(id: "fx-reply-file", kind: "file", name: "fixture-reply.txt")],
                                            turn: answer.turn)
            let incomplete = ThreadItem(guid: canonical.guid, ts: canonical.ts, fromMe: true, text: outgoingFixtureText,
                                        origin: "mairon", turn: ThreadTurnRef(id: raw, state: "replied"))
            let tombstone = ThreadItem(guid: canonical.guid, ts: canonical.ts, fromMe: true, retracted: true)
            switch outgoingFixtureStep {
            case 1:
                applyThread(ThreadPage(items: [incomplete], epoch: "first"), kind: .newest)
                if let local = messagesByLane["instinct"]?.first(where: { $0.id == id }) {
                    outgoingFixtureAck(local, state: "replied")
                }
            case 2:
                let dropsOutgoing = Self.outgoingRegressionRun?.hasSuffix("-retain-reply-mixed") == true
                applyThread(ThreadPage(items: dropsOutgoing ? [tombstone] : [incomplete, canonicalReply],
                                       epoch: "first"), kind: .after)
            case 3:
                applyThread(ThreadPage(items: [canonicalReply], epoch: "first"), kind: .after)
            default: break
            }
            return
        }
        switch outgoingFixtureStep {
        case 1:
            applyThread(ThreadPage(items: [], nextAfter: "v3:1:0000000000000000", stale: true, epoch: "first"), kind: .newest)
        case 2:
            let blank = ThreadItem(guid: canonical.guid, ts: 2, fromMe: true,
                                   text: mixed ? outgoingFixtureText : nil, origin: "mairon",
                                   turn: ThreadTurnRef(id: raw, state: "pending"))
            var fixtureRows = [blank]
            // Relay-row variants need their own turn id: a row whose turn matches
            // the local composer row is deduped in favor of that local row.
            if Self.outgoingRegressionRun?.hasSuffix("-ledger-failed-mixed") == true {
                fixtureRows.append(ThreadItem(guid: "fx-relay-failed", ts: 2, fromMe: true,
                                              text: "Disposable relay failed fixture", origin: "mairon",
                                              turn: ThreadTurnRef(id: UUID().uuidString, state: "failed")))
            }
            if Self.outgoingRegressionRun?.hasSuffix("-ledger-age-mixed") == true {
                fixtureRows.append(ThreadItem(guid: "fx-relay-aged",
                                              ts: Int(Date().timeIntervalSince1970 * 1000) - 7_200_000,
                                              fromMe: true, text: "Disposable relay aged fixture",
                                              origin: "mairon",
                                              turn: ThreadTurnRef(id: UUID().uuidString, state: "pending")))
            }
            applyThread(ThreadPage(items: fixtureRows, epoch: "first"), kind: .after)
        case 3 where Self.outgoingRegressionRun?.contains("-ledger-") == true:
            let state = Self.outgoingRegressionRun?.hasSuffix("-ledger-uncertain-mixed") == true ? "uncertain"
                : Self.outgoingRegressionRun?.hasSuffix("-ledger-failed-mixed") == true ? "failed" : "pending"
            let tombstone = ThreadItem(guid: canonical.guid, ts: 2, fromMe: true, retracted: true,
                                       origin: "mairon", turn: ThreadTurnRef(id: raw, state: state))
            applyThread(ThreadPage(items: [tombstone], epoch: "first"), kind: .after)
        case 3 where Self.outgoingRegressionRun?.hasSuffix("-retract-mixed") == true:
            let tombstone = ThreadItem(guid: canonical.guid, ts: 2, fromMe: true, retracted: true)
            applyThread(ThreadPage(items: [tombstone], epoch: "first"), kind: .after)
        case 3:
            if let local = messagesByLane["instinct"]?.first(where: { $0.id == id }) {
                outgoingFixtureAck(local, state: "replied")
            }
            applyThread(ThreadPage(items: [canonical, answer, incoming], epoch: "first"), kind: .after)
        case 4:
            applyThread(ThreadPage(items: [], reset: true, epoch: "first"), kind: .after)
        case 5:
            applyThread(ThreadPage(items: [canonical, answer, incoming, newer], epoch: "first"), kind: .newest)
        case 6:
            let delayed = ThreadItem(guid: canonical.guid, ts: 2, fromMe: true,
                                     origin: "mairon", turn: ThreadTurnRef(id: raw, state: "replied"))
            applyThread(ThreadPage(items: [delayed], epoch: "first"), kind: .after)
        default: break
        }
    }

    private var selectedLane: ChatLane? { lanes.first { $0.id == selectedLaneID } }
    private var messages: [LaneMessage] { messagesByLane[selectedLaneID] ?? [] }
    private var selectedScope: AttachmentScope { AttachmentScope(origin: origin, laneID: selectedLaneID) }
    private var attachmentDraftKey: String { ThreadAttachmentStore.metadataKey(scope: selectedScope, purpose: "draft") }
    private var draftAttachments: [ThreadAttachment] {
        attachmentsByDraftKey[attachmentDraftKey] ?? []
    }
    private var draftKey: String {
        #if MAIRON_UI_TEST_FIXTURES
        if Self.uiFixtureLanes != nil { return "mairon.threadDraft.\(origin).\(selectedLaneID)" }
        #endif
        if selectedLaneID == "instinct" {
            return startupScope?.draftKey ?? "mairon.threadDraft.unverified.\(origin).instinct"
        }
        return "mairon.threadDraft.\(origin).\(selectedLaneID)"
    }
    private var draftBinding: Binding<String> {
        let scope = draftKey
        return Binding(get: { draft }, set: { value in
            guard draftKey == scope else { return }
            if value != draft { foregroundSubmission = nil }
            liveDraftScope = scope
            draft = value
            guard !origin.isEmpty else { return }
            UserDefaults.standard.set(value, forKey: scope)
        })
    }
    private var showsMessagesHandoff: Bool {
        selectedLane?.id == "instinct"
            && InstinctMessageHandoff.route(relayOnline: selectedLane?.online == true,
                                            hasReply: replyDraft != nil,
                                            hasAttachments: !draftAttachments.isEmpty) == .messagesHandoff
            && InstinctMessageHandoff.url(contact: instinctContact, message: draft) != nil
    }

    /// The note's id is the draft's MAIRON correlation id, so the Messages row can be recognised in the thread.
    private func handOffToMessages() {
        let id = UUID()
        guard let url = InstinctMessageHandoff.url(contact: instinctContact, message: draft,
                                                   id: id.uuidString.lowercased()) else { return }
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        draft = ""
        UserDefaults.standard.set("", forKey: draftKey)
        mutateMessages(laneID: "instinct") {
            $0.append(LaneMessage(id: id, laneID: "instinct", text: text, createdAt: Date(),
                                  delivery: .handedOff, reply: nil, replyMedia: [],
                                  statusNote: "Sent with Messages; replies appear here when Mairon reconnects"))
        }
        systemOpenURL(url)
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                recipientHeader
                if let lane = selectedLane, !lane.online {
                    HStack(spacing: 8) {
                        Image(systemName: "wifi.slash")
                        Text("\(lane.name) is offline. Messages stay queued here.")
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Button("Retry") { Task { await refreshLanes() } }
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 16).padding(.vertical, 9)
                    .background(.quaternary)
                    .accessibilityIdentifier("lane-offline")
                } else if selectedLane == nil {
                    ContentUnavailableView("No destination selected",
                                           systemImage: "bubble.left.and.bubble.right",
                                           description: Text(connectionStatus))
                        .frame(maxHeight: .infinity)
                }
                if selectedLaneID == "instinct", selectedLane?.appHistory == true {
                    Picker("Conversation view", selection: Binding(get: { showSavedHistory }, set: selectSavedHistory)) {
                        Text("Messages").tag(false)
                        Text("Mairon").tag(true)
                    }
                    .pickerStyle(.segmented).padding(.horizontal, 16)
                    .accessibilityIdentifier("saved-history-view-picker")
                }
                if let revision = lanes.first(where: { $0.id == "instinct" && $0.appHistory == true })?.revision,
                   let pairing = client?.currentReplyPairing ?? Self.uiSavedHistorySession {
                    SavedMaironConversation(client: client, pairing: pairing, revision: revision,
                                            fixtureSession: Self.uiSavedHistorySession, active: savedHistoryVisible, connected: selectedLane?.online == true,
                                            refreshToken: savedHistoryRefresh)
                        .id(pairing + ":" + revision)
                }
                if !savedHistoryVisible { transcript }
                if Self.outgoingRegressionRun != nil {
                    Button("Fixture stage \(outgoingFixtureStep) · sends \(outgoingFixtureSends)") { advanceOutgoingFixture() }
                        .accessibilityIdentifier("outgoing-fixture-step")
                }
                if Self.chatLinkFixture {
                    Text(fixtureOpenReceipt ?? "No link opened")
                        .accessibilityIdentifier("chat-link-open-receipt")
                }
                #if MAIRON_UI_TEST_FIXTURES
                if Self.editorFixture, Self.uiFixtureLanes != nil {
                    if editorFixtureStage == 0 {
                        Button("Prepare synthetic conversation") { prepareEditorFixture() }
                            .accessibilityIdentifier("editor-proof-prepare")
                    } else {
                        Text(editorFixtureStage == 3 ? "Refresh applied" : "Synthetic conversation ready")
                            .font(.caption)
                    }
                }
                #endif
                if !savedHistoryVisible { composer }
            }
            .navigationTitle("Chat")
            .navigationBarTitleDisplayModeIfAvailable()
            #if os(iOS)
            // One header row: the recipient header below already opens the recipient chooser.
            .toolbar(.hidden, for: .navigationBar)
            #endif
            .toolbar {
                ToolbarItem(placement: .automatic) {
                    Button("Lanes", systemImage: "person.2") { chooseLane = true }
                        .labelStyle(.titleAndIcon)
                        .overlay(alignment: .topTrailing) {
                            if refreshing { ProgressView().controlSize(.mini).offset(x: 8, y: -7) }
                        }
                        .accessibilityLabel("Lanes")
                        .accessibilityIdentifier("lane-choose-recipient")
                }
            }
            .confirmationDialog("Lanes · Choose a recipient", isPresented: $chooseLane, titleVisibility: .visible) {
                ForEach(lanes) { lane in
                    Button {
                        selectLane(lane.id)
                    } label: {
                        Text([lane.name, lane.accountLabel, lane.online ? "online" : "offline"]
                            .compactMap { $0 }.joined(separator: " · "))
                            .lineLimit(1).truncationMode(.tail)
                    }
                }
                Button("Refresh destinations") { Task { await refreshLanes() } }
                Button("Browser shortcuts…") { showWebShortcuts = true }
            }
            .sheet(isPresented: $showWebShortcuts) { BrowserShortcutsSheet() }
            .task {
                await refreshLanes()
                await reconnectWhileQueued()
            }
            .refreshable { await refreshLanes() }
            #if MAIRON_UI_TEST_FIXTURES
            .onChange(of: draft) { _, _ in runEditorFixtureIfReady() }
            #endif
            .task(id: threadSyncKey) { await syncThread() }
            .onChange(of: observedPairingNonce) { _, _ in
                threadStoreGeneration &+= 1
                readerAnchor.invalidate()
                replyLinkSession.bind(client?.currentReplyPairing)
                #if MAIRON_UI_TEST_FIXTURES
                if Self.uiFixtureLanes != nil { return }
                #endif
                if let startupScope, startupScope.pairing != UUID(uuidString: observedPairingNonce) {
                    client = nil
                    setStartupScope(nil)
                    lanes = []
                    messagesByLane = [:]
                    Task { await refreshLanes() }
                }
            }
            .onChange(of: scenePhase) { _, phase in
                guard phase == .active else { return }
                recheckPendingMessages()
                Task { await refreshLanes() }
            }
            .onChange(of: selectedLaneID) { _, _ in
                foregroundSubmission = nil
                restoreLaneMessages()
                recheckPendingMessages()
                flushQueuedMessages()
            }
            .background(Color.clear)
        }
    }

    // MARK: Whole-conversation thread (Instinct lane only)

    private var savedHistoryVisible: Bool {
        showSavedHistory && selectedLaneID == "instinct" && selectedLane?.appHistory == true
            && (client?.currentReplyPairing != nil || Self.uiSavedHistorySession != nil)
    }
    private var showsThread: Bool { selectedLaneID == "instinct" && !savedHistoryVisible }

    private var localTurns: [LaneMessage] {
        guard showsThread else { return messages }
        return messages.filter { message in
            let visibility = Self.threadVisibility(message, by: threadStore)
            return visibility.outgoing || visibility.answer
        }
    }

    private static func threadVisibility(_ message: LaneMessage, by store: ThreadStore) -> (outgoing: Bool, answer: Bool) {
        let retracted = message.outgoingRetracted == true || store.retractedOutgoing(turn: message.id)
        let covered = message.delivery == .handedOff ? store.covers(handedOff: message.id)
            : store.coversVisibleOutgoing(turn: message.id, hasText: !message.text.isEmpty,
                                          attachmentCount: message.files.count)
        let answer = message.hasCachedAnswer && !store.coversVisibleIncomingAnswer(
            turn: message.id, hasText: message.reply?.isEmpty == false, attachmentCount: message.replyMedia.count)
        return (!retracted && !covered, answer)
    }

    private var transcriptTail: String {
        "\(selectedLaneID)|\(showsThread ? threadStore.items.last?.guid ?? "" : "")|\(localTurns.last?.id.uuidString ?? "")|\(localTurns.count)"
    }

    private var transcriptHasRows: Bool { !localTurns.isEmpty || (showsThread && !threadStore.items.isEmpty) }


    private var threadSyncKey: String {
        "\(origin)|\(selectedLaneID)|\(savedHistoryVisible)|\(scenePhase == .active)|\(client?.origin ?? (Self.uiFixtureThread == nil ? "" : "fixture"))|\(selectedLane?.id ?? "")|\(observedPairingNonce)|\(client?.currentReplyPairing ?? "")|\(selectedLane?.revision ?? "")"
    }

    private var threadKey: String? {
        #if MAIRON_UI_TEST_FIXTURES
        if Self.uiFixtureLanes != nil { return "mairon.thread.v1.\(origin)" }
        #endif
        return startupScope?.threadKey
    }

    private func persistThread(_ store: ThreadStore) {
        guard let threadKey else { return }
        UserDefaults.standard.set(try? JSONEncoder().encode(store.persisted()), forKey: threadKey)
    }

    private func setStartupScope(_ scope: ConversationStartupScope?) {
        guard startupScope != scope else { return }
        if startupScope != nil { readerAnchor.viewport.beginVisit() }
        startupScope = scope
        threadLoadedKey = nil
        threadStoreGeneration &+= 1
        readerAnchor.invalidate()
        threadStore = ThreadStore()
        threadLastSync = nil
        if selectedLaneID == "instinct" {
            liveDraftScope = nil
            draft = ""
            replyDraft = nil
            attachmentsByDraftKey[attachmentDraftKey] = []
        }
        guard let scope else { return }
        let cached = scope.restore()
        threadStore = cached.thread
        threadLoadedKey = scope.threadKey
        if selectedLaneID == "instinct" {
            draft = cached.draft
            // A later validated refresh may load reply/attachment metadata. Typing owns the draft scope.
        }
    }

    // Layout only: this does not change the legacy admission or echo rules.
    private enum VisibleThreadRow: Identifiable {
        case relay(ThreadItem)
        case anchoredOutgoing(LaneMessage, answerTime: Int)
        case local(root: ThreadEntry, descendants: [ThreadEntry])

        var id: String {
            switch self {
            case .relay(let item): return "relay:" + item.guid
            case .anchoredOutgoing(let message, _): return "local:" + message.id.uuidString
            case .local(let root, _): return "local:" + root.message.id.uuidString
            }
        }

        var timestamp: Double {
            switch self {
            case .relay(let item): return Double(item.ts)
            case .anchoredOutgoing(let message, let answerTime):
                // Preserve the existing outgoing-before-linked-answer behavior even if
                // the two devices' clocks disagree. No new correlation is inferred.
                return min(message.createdAt.timeIntervalSince1970 * 1_000, Double(answerTime))
            case .local(let root, _):
                // The legacy exchange stays intact; its root supplies its display time.
                return root.message.createdAt.timeIntervalSince1970 * 1_000
            }
        }
    }

    @ViewBuilder private func threadRows(_ proxy: ScrollViewProxy) -> some View {
        let links = replyLinkSession.visibleEdges(pairing: client?.currentReplyPairing, revision: selectedLane?.revision)
        if !links.isEmpty {
            DisclosureGroup("Saved Mairon reply links") {
                Text("Diagnostic IDs only. Up to 50 saved links, with no jump into Messages.")
                    .font(.caption).foregroundStyle(.secondary)
                ForEach(links) { link in
                    let child = String(link.childID.prefix(8))
                    let parent = String(link.parentID.prefix(8))
                    let target = link.parentKind == "reply_id" ? "answer to" : "message"
                    Text("Message \(child) replies to \(target) \(parent)")
                        .font(.caption.monospaced())
                        .accessibilityLabel("Mairon message \(link.childID) replies to \(target) \(link.parentID)")
                }
            }
            .font(.caption)
        }
        if threadStore.canLoadEarlier {
            Button {
                loadEarlier()
            } label: {
                if threadLoadingEarlier { ProgressView().controlSize(.small) } else { Text("Load earlier messages") }
            }
            .font(.footnote)
            .frame(maxWidth: .infinity)
            .disabled(threadLoadingEarlier)
            .accessibilityIdentifier("thread-load-earlier")
        }
        if let notice = threadNotice {
            Text(notice).font(.caption).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity)
                .accessibilityIdentifier("thread-notice")
        }
        if threadStore.stale || threadSyncFailing {
            Label(staleBannerText, systemImage: "exclamationmark.arrow.triangle.2.circlepath")
                .font(.caption).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity)
                .accessibilityIdentifier("thread-stale-banner")
        }
        ForEach(orderedThreadRows) { row in
            orderedThreadRow(row, proxy)
        }
    }

    private var orderedThreadRows: [VisibleThreadRow] {
        let visibleLocalTurns = localTurns
        let outgoing = visibleLocalTurns.filter { Self.threadVisibility($0, by: threadStore).outgoing }
        let outgoingIDs = Set(outgoing.map(\.id))
        let answerIDs = Set(visibleLocalTurns.filter { Self.threadVisibility($0, by: threadStore).answer }.map(\.id))
        let relayRows = threadStore.items.filter { item in
            // Keep the inbound and outbound fallbacks independent.
            guard !item.retracted else { return true }
            if item.fromMe, item.origin == "mairon", let id = item.turn?.id.flatMap(UUID.init(uuidString:)) {
                return !outgoingIDs.contains(id)
            }
            if !item.fromMe, let id = item.turn?.answers.flatMap(UUID.init(uuidString:)) {
                return !answerIDs.contains(id)
            }
            return true
        }
        let outgoingAnchors = Self.anchorOutgoingFallbacks(outgoing, beforeAnswersIn: relayRows)
        let anchoredIDs = Set(outgoingAnchors.values.map(\.id))
        var rows: [VisibleThreadRow] = relayRows.flatMap { item -> [VisibleThreadRow] in
            if let local = outgoingAnchors[item.guid] {
                return [.anchoredOutgoing(local, answerTime: item.ts), .relay(item)]
            }
            return [.relay(item)]
        }
        let unanchored = visibleLocalTurns.filter { !anchoredIDs.contains($0.id) }
        // Interleave at the top level only. Splitting depth-first entries would
        // let an unrelated row separate a nested reply from its parent.
        var groups: [(root: ThreadEntry, descendants: [ThreadEntry])] = []
        for entry in threadLayout(unanchored) {
            if entry.depth == 0 || groups.isEmpty {
                groups.append((entry, []))
            } else {
                groups[groups.count - 1].descendants.append(entry)
            }
        }
        rows += groups.map { .local(root: $0.root, descendants: $0.descendants) }
        return rows.enumerated().sorted { a, b in
            a.element.timestamp == b.element.timestamp ? a.offset < b.offset : a.element.timestamp < b.element.timestamp
        }.map(\.element)
    }

    @ViewBuilder private func orderedThreadRow(_ row: VisibleThreadRow, _ proxy: ScrollViewProxy) -> some View {
        switch row {
        case .relay(let item):
            ThreadItemRow(
                item: item,
                answered: item.turn?.id.flatMap(UUID.init(uuidString:)).map(threadStore.answered(turn:)) ?? false,
                quoteLoaded: item.replyTo.map { threadStore.contains(guid: $0.guid) } ?? false,
                showQuote: !(item.replyTo.map { threadStore.isRetracted(guid: $0.guid) } ?? false),
                onQuote: { guid in
                    // Explicit quote navigation supersedes the outstanding older-page gesture.
                    // Do not prepend under the new location or advance the older cursor: the reader
                    // can retry from the same point if they return to Load Earlier.
                    earlierIntentGeneration &+= 1
                    readerAnchor.invalidate()
                    withAnimation { proxy.scrollTo(guid, anchor: .center) }
                }
            )
            .environment(\.openURL, linkOpener)
            .background(GeometryReader { geometry in
                Color.clear.preference(key: ReaderRowFramesKey.self,
                                       value: [item.guid: geometry.frame(in: .named("transcript-scroll"))])
            })
            .id(item.guid)
        case .anchoredOutgoing(let local, _):
            messageRow(local, showAnswer: false).id(local.id)
        case .local(let root, let descendants):
            ForEach([root] + descendants, id: \.message.id) { entry in
                let message = entry.message
                let visibility = Self.threadVisibility(message, by: threadStore)
                threadedRow(entry, showOutgoing: visibility.outgoing, showAnswer: visibility.answer,
                            showReplyQuote: message.outgoingRetracted != true && !threadStore.retractedOutgoing(turn: message.id))
                    .id(message.id)
            }
        }
    }

    /// Retain the existing explicit outgoing fallback link when an answer names it.
    private static func anchorOutgoingFallbacks(_ outgoing: [LaneMessage], beforeAnswersIn rows: [ThreadItem]) -> [String: LaneMessage] {
        var unmatched = Dictionary(outgoing.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        var anchored: [String: LaneMessage] = [:]
        for row in rows where !row.fromMe {
            guard let id = row.turn?.answers.flatMap(UUID.init(uuidString:)),
                  let local = unmatched.removeValue(forKey: id) else { continue }
            anchored[row.guid] = local
        }
        return anchored
    }

    private var staleBannerText: String {
        guard let threadLastSync else { return "Can't reach Messages on the Mac. Showing the last synced conversation." }
        return "Can't reach Messages on the Mac. Last synced \(threadLastSync.formatted(date: .omitted, time: .shortened))."
    }

    private func threadFetcher() -> ((ThreadRequest) async throws -> ThreadPage)? {
        if let fixture = Self.uiFixtureThread { return fixture }
        guard let client else { return nil }
        return { try await client.thread($0) }
    }

    private func restoreThread() {
        guard let threadKey, threadLoadedKey != threadKey else { return }
        threadLoadedKey = threadKey
        threadStoreGeneration &+= 1
        threadStore = UserDefaults.standard.data(forKey: threadKey)
            .flatMap { try? JSONDecoder().decode(ThreadStore.self, from: $0) } ?? ThreadStore()
    }

    #if MAIRON_UI_TEST_FIXTURES
    /// UI-test readback only: records which synthetic first/last rows the store has committed.
    private static func markAppliedForUITest(_ store: ThreadStore) {
        guard let dir = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_RELEASE_DIR"], !dir.isEmpty else { return }
        if let last = store.items.last?.guid { FileManager.default.createFile(atPath: dir + "/applied-last-\(last)", contents: Data()) }
        if let first = store.items.first?.guid { FileManager.default.createFile(atPath: dir + "/applied-first-\(first)", contents: Data()) }
    }
    #endif

    private func applyThread(_ page: ThreadPage, kind: ThreadPageKind) {
        var next = threadStore
        let result = next.apply(page, kind: kind)
        if result == .restarted || next.epoch != threadStore.epoch || (kind == .after && page.reset) {
            threadStoreGeneration &+= 1
            readerAnchor.invalidate()
        }
        threadLastSync = Date()
        guard next != threadStore else { return }
        threadStore = next
        persistThread(next)
        #if MAIRON_UI_TEST_FIXTURES
        Self.markAppliedForUITest(next)
        #endif
        if let original = messagesByLane["instinct"] {
            var changed = false
            let retained = original.compactMap { message -> LaneMessage? in
                let visibility = Self.threadVisibility(message, by: next)
                let retracted = message.outgoingRetracted == true || next.retractedOutgoing(turn: message.id)
                if !visibility.outgoing && !visibility.answer
                    && (retracted || message.delivery == .replied || message.delivery == .handedOff) {
                    changed = true
                    return nil
                }
                guard retracted, message.outgoingRetracted != true else { return message }
                // Persist the independent incoming fallback without the unsent outgoing content or quote.
                var answerOnly = message
                answerOnly.outgoingRetracted = true
                answerOnly.text = ""
                answerOnly.attachment = nil
                answerOnly.additionalAttachments = nil
                answerOnly.inReplyTo = nil
                answerOnly.messageID = nil
                changed = true
                return answerOnly
            }
            if changed { mutateMessages(laneID: "instinct") { $0 = retained } }
        }
    }

    /// Foreground only: one request in flight, long-polling for rows after the stored cursor.
    private func syncThread() async {
        guard showsThread, selectedLane != nil, scenePhase == .active, !origin.isEmpty,
              let fetch = threadFetcher() else { return }
        let expectedOrigin = origin
        let expectedPairing = client?.currentReplyPairing
        let expectedRevision = selectedLane?.revision
        restoreThread()
        var backoff = ThreadBackoff()
        // Reply-edge asks run beside the feed and end with this sync session (see ReplyEdgeChecker).
        // The fence makes this session invalid the moment it is cancelled or replaced, even at the same
        // origin and pairing, and is checked on the main actor at the write itself.
        let fence = edgeFence
        let edgeSession = fence.begin()
        let edgeChecker = ReplyEdgeChecker(
            status: { [client] id in
                guard let client else { throw InstinctClientError.invalidResponse }
                // Paired with a lane revision: one exact request settles ordinary and Saved Mairon turns.
                if let pairing = expectedPairing, let revision = expectedRevision {
                    return try await client.threadTurnStatus(id: id, revision: revision, pairing: pairing)
                }
                // Unpaired: Saved Mairon turns can't be asked about, so only ordinary turns settle here.
                let turn = try await client.status(id: id, lane: "instinct")
                return ThreadTurnRef(id: turn.id.uuidString, state: turn.state)
            },
            deliver: { id, state in
                await MainActor.run {
                    _ = fence.commit(edgeSession) {
                        settleAnsweredTurn(id, state: state, origin: expectedOrigin, pairing: expectedPairing,
                                           revision: expectedRevision)
                    }
                }
            })
        defer {
            fence.end(edgeSession)
            Task { await edgeChecker.cancel() }
        }
        await withTaskCancellationHandler {
            while !Task.isCancelled, origin == expectedOrigin, scenePhase == .active,
                  client?.currentReplyPairing == expectedPairing {
                let request = threadStore.nextRequest()
                replyLinkSession.bind(client?.currentReplyPairing)
                let linkGeneration = replyLinkSession.generation
                do {
                    let page = try await fetch(request)
                    guard !Task.isCancelled, origin == expectedOrigin,
                          client?.currentReplyPairing == expectedPairing else { return }
                    if request.kind != .before {
                        replyLinkSession.accept(page, requestedAt: linkGeneration, currentPairing: client?.currentReplyPairing)
                    }
                    applyThread(page, kind: request.kind)
                    threadSyncFailing = false
                    backoff.succeeded(empty: page.items.isEmpty && !page.hasMore)
                    await edgeChecker.offer(threadStore.replyEdgeTurns())
                } catch InstinctClientError.threadInvalid {
                    guard !Task.isCancelled, origin == expectedOrigin,
                          client?.currentReplyPairing == expectedPairing else { return }
                    replyLinkSession.accept(nil, requestedAt: linkGeneration, currentPairing: client?.currentReplyPairing)
                    var next = threadStore
                    next.invalidateCursors()
                    threadStoreGeneration &+= 1
                    readerAnchor.invalidate()
                    threadStore = next
                    persistThread(next)
                    backoff.failed()
                } catch {
                    guard !Task.isCancelled, origin == expectedOrigin,
                          client?.currentReplyPairing == expectedPairing else { return }
                    replyLinkSession.accept(nil, requestedAt: linkGeneration, currentPairing: client?.currentReplyPairing)
                    threadSyncFailing = true
                    backoff.failed()
                }
                if backoff.delay > 0 { try? await Task.sleep(for: .seconds(backoff.delay)) }
            }
        } onCancel: {
            fence.end(edgeSession)
        }
    }

    /// Later pages never re-send a cached header, so a turn answered with a native iMessage reply would
    /// keep reading "no reply yet". The relay's exact answer for one turn lands here on its own, outside
    /// paging, only inside its sync session's fence; an answer for a hidden or background view, or an
    /// earlier origin or pairing, is dropped. A reply the relay could not tie to the turn leaves it awaiting.
    private func settleAnsweredTurn(_ id: UUID, state: String, origin expectedOrigin: String,
                                    pairing expectedPairing: String?, revision expectedRevision: String?) {
        guard !Task.isCancelled, showsThread, scenePhase == .active, origin == expectedOrigin,
              client?.currentReplyPairing == expectedPairing, selectedLane?.revision == expectedRevision else { return }
        var next = threadStore
        guard next.settle(turn: id, state: state) else { return }
        threadStore = next
        persistThread(next)
    }

    private func loadEarlier() {
        guard !threadLoadingEarlier, let request = threadStore.earlierRequest(), let fetch = threadFetcher() else { return }
        threadLoadingEarlier = true
        threadNotice = nil
        let scope = threadSyncKey
        let pairing = client?.currentReplyPairing
        let generation = threadStoreGeneration
        let earlierIntent = earlierIntentGeneration
        let visit = earlierVisitGeneration
        let epoch = threadStore.epoch
        func isCurrent() -> Bool {
            !Task.isCancelled && earlierVisitGeneration == visit && threadSyncKey == scope && client?.currentReplyPairing == pairing
                && threadStoreGeneration == generation && threadStore.epoch == epoch
                && earlierIntentGeneration == earlierIntent
                && threadStore.earlierRequest() == request
        }
        readerAnchor.remember()
        let token = readerAnchor.generation
        let anchorGuid = readerAnchor.pendingGuid
        #if MAIRON_UI_TEST_FIXTURES
        if let pending = readerAnchor.fixturePending {
            recordHeldResizeFixture("captured", "\(pending.guid) \(pending.minY) \(pending.height) \(pending.viewportHeight)")
        }
        #endif
        Task {
            defer {
                if earlierVisitGeneration == visit { threadLoadingEarlier = false }
                #if MAIRON_UI_TEST_FIXTURES
                if let dir = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_RELEASE_DIR"], !dir.isEmpty {
                    let tail = threadStore.items.last?.guid ?? "empty"
                    FileManager.default.createFile(atPath: dir + "/earlier-finished-\(tail)", contents: Data())
                }
                #endif
            }
            do {
                let page = try await fetch(request)
                // An older visit cannot mutate the store, clear a fresh loading lock, or touch its anchor.
                guard earlierVisitGeneration == visit else { return }
                // An older page is not authority to reset a newer or different transcript.
                guard isCurrent(), let epoch, page.epoch == epoch, !page.reset else {
                    if readerAnchor.generation == token { readerAnchor.invalidate() }
                    return
                }
                // Live pre/post state around this one application: the old head must survive the same store
                // and a different row must now be first. A restarted store or an unrelated head change fails this.
                let headNow = threadStore.items.first?.guid
                applyThread(page, kind: .before)
                guard let headNow, threadStore.contains(guid: headNow), threadStore.items.first?.guid != headNow else {
                    readerAnchor.invalidate()
                    return
                }
                if readerAnchor.generation == token, threadStore.contains(guid: anchorGuid ?? "") {
                    restoreTick += 1
                } else if readerAnchor.navigation != nil {
                    // A prepend can itself shift the lazy stack. Honor a deliberate location selected
                    // while this page was held, not the reading position captured before that action.
                    earlierNavigationTick += 1
                } else { readerAnchor.invalidate() }
            } catch {
                guard earlierVisitGeneration == visit else { return }
                if readerAnchor.generation == token { readerAnchor.invalidate() }
                guard isCurrent() else { return }
                threadNotice = "Couldn’t load earlier messages. Try again."
                #if MAIRON_UI_TEST_FIXTURES
                if ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_VISIT_PREPEND"] == "error",
                   let dir = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_RELEASE_DIR"] {
                    FileManager.default.createFile(atPath: dir + "/visit-obsolete-notice", contents: Data())
                }
                #endif
            }
        }
    }

    private var recipientHeader: some View {
        Button { chooseLane = true } label: {
            HStack(spacing: 10) {
                ZStack(alignment: .bottomTrailing) {
                    Image("MaironPortrait").resizable().scaledToFill()
                        .frame(width: 38, height: 38).clipShape(Circle())
                    Circle().fill(selectedLane?.online == true ? .green : .orange)
                        .frame(width: 10, height: 10)
                        .overlay(Circle().stroke(.background, lineWidth: 1.5))
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(selectedLane?.name ?? "Select a recipient")
                        .font(.headline).foregroundStyle(.primary)
                        .accessibilityIdentifier("lane-recipient")
                    if let account = selectedLane?.accountLabel {
                        Text(account)
                            .font(.caption).foregroundStyle(.secondary)
                            .lineLimit(1).truncationMode(.tail)
                            .accessibilityIdentifier("lane-account")
                    }
                    Text(selectedLane.map { "\($0.kind) · \($0.online ? "available" : "offline")" }
                         ?? connectionStatus)
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "chevron.down").font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
            }
            .padding(.horizontal, 16).padding(.vertical, 11)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("lane-recipient-header")
    }

    private var transcript: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 18) {
                    if selectedLane != nil && messages.isEmpty && !showsThread {
                        VStack(spacing: 10) {
                            Image("MaironPortrait").resizable().scaledToFill()
                                .frame(width: 56, height: 56).clipShape(Circle())
                            Text("Message \(selectedLane?.name ?? "your assistant")")
                                .font(.title3.weight(.semibold))
                            Text("Your message goes directly to this recipient.")
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                        .frame(maxWidth: .infinity, minHeight: 340)
                        .accessibilityIdentifier("lane-empty-thread")
                    }
                    if showsThread {
                        threadRows(proxy)
                    } else {
                        ForEach(threadLayout(messages), id: \.message.id) { entry in
                            threadedRow(entry)
                                .id(entry.message.id)
                        }
                    }
                    Color.clear.frame(height: 1)
                        .background(GeometryReader { geometry in
                            Color.clear.preference(key: ConversationTailFrameKey.self,
                                value: geometry.frame(in: .named("transcript-scroll")).maxY)
                        })
                        .id("lane-bottom")
                }
                .padding(.horizontal, 16).padding(.vertical, 18)
            }
            .coordinateSpace(name: "transcript-scroll")
            .onPreferenceChange(ReaderRowFramesKey.self) { readerAnchor.frames = $0 }
            .onPreferenceChange(ConversationTailFrameKey.self) { readerAnchor.tailY = $0 }
            .background(GeometryReader { geometry in
                Color.clear
                    .onAppear { readerAnchor.viewportHeight = geometry.size.height }
                    .onChange(of: geometry.size.height) { _, height in
                        readerAnchor.viewportHeight = height
                        #if MAIRON_UI_TEST_FIXTURES
                        if readerAnchor.pendingGuid != nil {
                            recordHeldResizeFixture("resized", "\(height)")
                        }
                        #endif
                    }
            })
            .scrollDismissesKeyboard(.interactively)
            .scrollBounceBehavior(.always)
            .simultaneousGesture(DragGesture(minimumDistance: 12).onChanged { _ in
                readerAnchor.viewport.readerDidNavigate()
                readerAnchor.tailY = nil
                readerAnchor.invalidate()
            }.onEnded { gesture in
                let delta = gesture.translation
                if composerFocused && delta.height > 64 && delta.height > abs(delta.width) {
                    composerFocused = false
                }
            })
            // Initial hydration may position the tail once. Passive layout/foreground changes do not
            // use a SwiftUI default anchor: that also applies on content or viewport size changes.
            .onChange(of: transcriptTail, initial: true) { _, _ in
                let update = readerAnchor.viewport.contentChanged(hasRows: transcriptHasRows,
                    nearTail: ConversationViewportPolicy.isNearTail(tailY: readerAnchor.tailY.map { Double($0) },
                                                                      viewportHeight: Double(readerAnchor.viewportHeight)),
                    focused: composerFocused, active: scenePhase == .active)
                guard update != .keepPosition else { return }
                let generation = readerAnchor.generation
                DispatchQueue.main.async {
                    guard readerAnchor.generation == generation, !composerFocused, scenePhase == .active else { return }
                    var transaction = Transaction(); transaction.disablesAnimations = true
                    withTransaction(transaction) { proxy.scrollTo("lane-bottom", anchor: .bottom) }
                }
            }
            .onChange(of: selectedLaneID) { _, _ in
                readerAnchor.invalidate()
                readerAnchor.viewport.readerDidNavigate()
                scrollToTranscriptBottom(proxy)
            }
            .onChange(of: origin) { _, _ in readerAnchor.invalidate() }
            .onDisappear { readerAnchor.invalidate() }
            .onChange(of: ownSendTick) { _, _ in
                readerAnchor.viewport.readerDidNavigate()
                readerAnchor.recordNavigation(.bottom, whileLoadingEarlier: threadLoadingEarlier)
                scrollToTranscriptBottom(proxy)
            }
            .onChange(of: earlierNavigationTick) { _, _ in
                guard let navigation = readerAnchor.takeNavigation() else { return }
                let token = readerAnchor.generation
                DispatchQueue.main.async {
                    guard readerAnchor.generation == token else { return }
                    var transaction = Transaction(); transaction.disablesAnimations = true
                    withTransaction(transaction) {
                        switch navigation {
                        case .bottom: proxy.scrollTo("lane-bottom", anchor: .bottom)
                        }
                    }
                }
            }
            // Restore the reading position only for one exact successful older-page prepend that the reader
            // has not interacted with since it was requested.
            .onChange(of: restoreTick) { _, _ in
                guard let pending = readerAnchor.takePending() else { return }
                // Restore the captured fraction of the old free viewport. Using the new
                // height changes that fraction when a resize or rotation lands mid-prepend.
                let room = pending.viewportHeight - pending.height
                let unit = room > 1 ? min(max(pending.minY / room, 0), 1) : 0
                DispatchQueue.main.async {
                    // One-shot ownership: any drag, send, lane/origin change, view disappearance or newer
                    // capture bumped the generation after this restore was scheduled.
                    guard readerAnchor.generation == pending.generation else { return }
                    var transaction = Transaction(); transaction.disablesAnimations = true
                    withTransaction(transaction) { proxy.scrollTo(pending.guid, anchor: UnitPoint(x: 0.5, y: unit)) }
                    #if MAIRON_UI_TEST_FIXTURES
                    recordHeldResizeFixture("restored", "\(pending.guid) \(readerAnchor.viewportHeight) \(unit)")
                    #endif
                }
            }
        }
    }

    #if MAIRON_UI_TEST_FIXTURES
    // Opt-in simulator observations only; the production restore does not read them.
    private func recordHeldResizeFixture(_ step: String, _ values: String) {
        let env = ProcessInfo.processInfo.environment
        guard env["MAIRON_UI_FIXTURE_HELD_RESIZE"] == "1", let dir = env["MAIRON_UI_FIXTURE_RELEASE_DIR"] else { return }
        try? values.write(to: URL(fileURLWithPath: dir).appendingPathComponent("held-resize-\(step)"), atomically: true, encoding: .utf8)
    }
    #endif

    private func scrollToTranscriptBottom(_ proxy: ScrollViewProxy) {
        withAnimation(.easeOut(duration: 0.2)) {
            proxy.scrollTo("lane-bottom", anchor: .bottom)
        }
    }

    /// In-app threading only. Replies are tracked by relay message ID and sent as ordinary flat messages.
    private struct ThreadEntry { let message: LaneMessage; let depth: Int; let replyCount: Int }

    private func canSelectReply(_ message: LaneMessage, incoming: Bool, id: String, lane: ChatLane) -> Bool {
        guard lane.id == "instinct" else { return true }
        let target = ChatReplyTarget(lane: lane.id, kind: incoming ? "reply_id" : "message_id", id: id)
        return uniqueLocalParent(target, revision: lane.revision)?.id == message.id
    }

    private func uniqueLocalParent(_ target: ChatReplyTarget, revision: String?) -> LaneMessage? {
        guard !target.id.isEmpty, target.kind == "message_id" || target.kind == "reply_id" else { return nil }
        let matches = messages.filter { other in
            other.laneID == target.lane && other.revision == revision
                && (target.kind == "message_id" ? other.messageID == target.id : other.replyID == target.id)
        }
        guard matches.count == 1, let parent = matches.first,
              parent.delivery == .waiting || parent.delivery == .replied,
              parent.outgoingRetracted != true,
              target.kind != "reply_id" || parent.hasCachedAnswer else { return nil }
        return parent
    }

    private func threadParent(of message: LaneMessage, visible: [LaneMessage]) -> LaneMessage? {
        guard let draft = message.inReplyTo, draft.revision == message.revision,
              draft.target.lane == message.laneID else { return nil }
        let target = draft.target
        guard let parent = uniqueLocalParent(target, revision: message.revision),
              parent.id != message.id, parent.createdAt < message.createdAt,
              visible.contains(where: { $0.id == parent.id }) else { return nil }
        if showsThread {
            let visibility = Self.threadVisibility(parent, by: threadStore)
            guard target.kind == "message_id" ? visibility.outgoing : visibility.answer else { return nil }
        }
        return parent
    }

    private func threadLayout(_ all: [LaneMessage]) -> [ThreadEntry] {
        var children: [UUID: [LaneMessage]] = [:]
        var roots: [LaneMessage] = []
        for message in all {
            if let parent = threadParent(of: message, visible: all) { children[parent.id, default: []].append(message) }
            else { roots.append(message) }
        }
        var result: [ThreadEntry] = []
        var seen = Set<UUID>()
        func walk(_ message: LaneMessage, _ depth: Int) {
            guard seen.insert(message.id).inserted else { return }
            let kids = children[message.id] ?? []
            result.append(ThreadEntry(message: message, depth: depth, replyCount: kids.count))
            for kid in kids { walk(kid, min(depth + 1, 3)) }
        }
        for root in roots { walk(root, 0) }
        for message in all where !seen.contains(message.id) { walk(message, 0) }
        return result
    }

    /// Mac acceptance is not confirmed delivery: an hour-old waiting row shows
    /// its age instead of a bare "Sent" that reads as freshly on its way.
    private func waitingLabel(for message: LaneMessage) -> String {
        let age = Date().timeIntervalSince(message.createdAt)
        guard age >= 3600 else { return "Accepted · awaiting reply" }
        return "Accepted · \(Int(age / 3600))h, no reply yet"
    }

    @ViewBuilder private func threadedRow(_ entry: ThreadEntry, showOutgoing: Bool = true, showAnswer: Bool = true,
                                          showReplyQuote: Bool = true) -> some View {
        let outgoingOnly = !entry.message.hasCachedAnswer
        VStack(alignment: .leading, spacing: 4) {
            messageRow(entry.message, showOutgoing: showOutgoing, showAnswer: showAnswer,
                       showReplyQuote: showReplyQuote, threaded: entry.depth > 0)
            if entry.replyCount > 0 {
                Label("\(entry.replyCount) \(entry.replyCount == 1 ? "reply" : "replies") in thread",
                      systemImage: "arrow.turn.down.right")
                    .font(.caption2).foregroundStyle(.secondary)
                    .accessibilityIdentifier("lane-thread-count")
            }
        }
        .padding(.leading, entry.depth > 0 && !outgoingOnly ? CGFloat(entry.depth) * 16 : 0)
        .padding(.trailing, entry.depth > 0 && outgoingOnly ? 12 : 0)
        .overlay(alignment: outgoingOnly ? .trailing : .leading) {
            if entry.depth > 0 {
                // Rail hugs the side the bubble sits on, so the reply reads as attached to its parent.
                RoundedRectangle(cornerRadius: 1).fill(Color.accentColor.opacity(0.55)).frame(width: 3)
                    .padding(.leading, outgoingOnly ? 0 : CGFloat(entry.depth - 1) * 16 + 4)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(entry.depth > 0 ? "lane-thread-child" : "lane-thread-root")
    }

    @ViewBuilder private func replyMenuItem(_ message: LaneMessage, incoming: Bool) -> some View {
        if let id = incoming ? message.replyID : message.messageID,
           let lane = selectedLane, lane.threadedReplies == true,
           message.revision == lane.revision, !id.isEmpty,
           canSelectReply(message, incoming: incoming, id: id, lane: lane) {
            Button("Reply", systemImage: "arrowshape.turn.up.left") { beginReply(message, incoming: incoming, id: id, lane: lane) }
        }
    }

    private func copyText(_ value: String) {
        #if os(iOS)
        UIPasteboard.general.string = value
        #elseif os(macOS)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(value, forType: .string)
        #endif
    }

    private func beginReply(_ message: LaneMessage, incoming: Bool, id: String, lane: ChatLane) {
        let target = ChatReplyTarget(lane: lane.id, kind: incoming ? "reply_id" : "message_id", id: id)
        let label = incoming ? message.reply ?? "" : (message.text.isEmpty ? message.fileSummary : message.text)
        selectReply(ReplyDraft(target: target, label: String(label.prefix(160)), revision: lane.revision))
        composerFocused = true
    }

    @ViewBuilder private func messageRow(_ message: LaneMessage, showOutgoing: Bool = true,
                                         showAnswer: Bool = true, showReplyQuote: Bool = true,
                                         threaded: Bool = false) -> some View {
        if showOutgoing && message.outgoingRetracted != true {
            VStack(alignment: .trailing, spacing: 4) {
                if let quoted = message.inReplyTo, !threaded {
                    Label(quoted.label, systemImage: "arrow.turn.up.left")
                        .font(.caption).foregroundStyle(.secondary).lineLimit(2)
                }
                if !message.text.isEmpty {
                    HStack {
                        Spacer(minLength: 40)
                        ChatLinkedMessage(message: message.text)
                            .environment(\.openURL, linkOpener)
                            .font(.body).foregroundStyle(.white)
                            .padding(.horizontal, 15).padding(.vertical, 10)
                            .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 21, style: .continuous))
                    }
                }
                ForEach(message.files) { attachment in
                    HStack(spacing: 9) {
                        AttachmentThumbnail(attachment: attachment,
                                            scope: AttachmentScope(origin: origin, laneID: message.laneID))
                        VStack(alignment: .leading, spacing: 2) {
                            Text(attachment.name).font(.caption.weight(.medium)).lineLimit(1)
                            Text(attachment.kind.capitalized).font(.caption2).foregroundStyle(.secondary)
                        }
                        .foregroundStyle(.primary)
                    }
                    .padding(9)
                    .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
                }
                deliveryLabel(message)
                replyButton(message, incoming: false)
            }
            .frame(maxWidth: .infinity, alignment: .trailing)
            .contextMenu {
                replyMenuItem(message, incoming: false)
                if !message.text.isEmpty { Button("Copy message", systemImage: "doc.on.doc") { copyText(message.text) } }
            }
        }

        if showAnswer && message.hasCachedAnswer {
            VStack(alignment: .leading, spacing: 8) {
                if let lane = selectedLane {
                    HStack(spacing: 7) {
                        Image("MaironPortrait").resizable().scaledToFill()
                            .frame(width: 24, height: 24).clipShape(Circle())
                        Text(lane.name).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                        Text("replied").font(.caption).foregroundStyle(.tertiary)
                        Spacer()
                    }
                }
                if showReplyQuote && message.outgoingRetracted != true {
                    HStack(spacing: 6) {
                        Image(systemName: "arrow.turn.up.left").font(.caption2)
                        Text(message.text.isEmpty ? message.fileSummary : message.text).lineLimit(1).font(.caption).foregroundStyle(.secondary)
                    }
                    .padding(.horizontal, 10).padding(.vertical, 7)
                    .background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
                }
                if let reply = message.reply {
                    ChatLinkedMessage(message: reply)
                        .environment(\.openURL, linkOpener).font(.body)
                }
                ThreadMedia(lane: message.laneID, turnID: message.id, attachments: message.replyMedia)
                replyButton(message, incoming: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.leading, 4).padding(.trailing, 36)
            .contextMenu {
                replyMenuItem(message, incoming: true)
                if let reply = message.reply, !reply.isEmpty { Button("Copy message", systemImage: "doc.on.doc") { copyText(reply) } }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("lane-reply-\(message.id.uuidString)")

        }
    }

    @ViewBuilder private func deliveryLabel(_ message: LaneMessage) -> some View {
        switch message.delivery {
        case .queued:
            HStack(spacing: 12) {
                Text(message.statusNote ?? "Queued for \(selectedLane?.name ?? "recipient")")
                Button("Cancel") { cancelQueued(message.id) }
                    .accessibilityIdentifier("lane-cancel-\(message.id.uuidString)")
            }
            .font(.caption).foregroundStyle(.secondary)
        case .sending:
            HStack(spacing: 6) {
                ProgressView().controlSize(.mini)
                Text(message.statusNote ?? message.attachment.map { "Uploading \($0.name)…" } ?? "Sending…")
                if message.attachment != nil && !dispatchedAttachmentIDs.contains(message.id) {
                    Button("Cancel") { cancelAttachmentPreparation(message) }
                        .accessibilityIdentifier("lane-cancel-upload-\(message.id.uuidString)")
                }
            }
            .font(.caption).foregroundStyle(.secondary)
        case .waiting: Text(waitingLabel(for: message)).font(.caption).foregroundStyle(.secondary)
        case .replied: EmptyView()
        case .uncertain: Text("Delivery unconfirmed").font(.caption).foregroundStyle(.orange)
        case .handedOff: Text(message.statusNote ?? "Sent with Messages").font(.caption).foregroundStyle(.secondary)
        case .failed:
            HStack(spacing: 8) {
                Text(message.statusNote ?? "This assistant couldn’t accept the attachment.")
                Button("Remove") { removeFailedMessage(message) }
                    .accessibilityIdentifier("lane-remove-failed-\(message.id.uuidString)")
            }
            .font(.caption).foregroundStyle(.red)
        }
    }

    private var composer: some View {
        VStack(spacing: 6) {
            Divider()
            if let reply = replyDraft {
                HStack {
                    Label("Replying to \(reply.label)", systemImage: "arrow.turn.up.left")
                        .font(.subheadline).lineLimit(2)
                    Spacer()
                    Button { selectReply(nil) } label: { Image(systemName: "xmark.circle.fill") }
                        .accessibilityLabel("Cancel reply")
                        .accessibilityIdentifier("cancel-reply")
                }.padding(.horizontal, 16)
            }
            if let lane = selectedLane {
                AttachmentComposer(
                    scope: selectedScope,
                    laneName: lane.name,
                    supported: lane.attachments == true,
                    attachments: draftAttachments,
                    onAdd: addDraftAttachment,
                    onRemove: removeDraftAttachment,
                    onImporting: { scope, busy in
                        if busy { importing.insert(scope) } else { importing.remove(scope) }
                    },
                    maximumItems: lane.attachmentLimit,
                    allowedKinds: lane.attachmentKinds,
                    messageControls: messageControls,
                    batchLimit: batchLimit,
                    composerBackground: composerBackground
                )
            } else {
                AttachmentComposer.messageBar(background: composerBackground) { messageControls }
            }
            if let notice = uploadNoticeByLane[selectedLaneID] {
                Text(notice).font(.caption).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20)
            }
            if showsMessagesHandoff {
                Button { handOffToMessages() } label: {
                    Label("Open in Messages", systemImage: "arrow.up.right.message")
                        .font(.caption)
                }
                .accessibilityIdentifier("lane-messages-fallback")
                .frame(maxWidth: .infinity, alignment: .trailing)
                .padding(.horizontal, 20).padding(.bottom, 5)
            }
        }
    }

    private var messageControls: LaneMessageControls {
        LaneMessageControls(laneName: selectedLane?.name, draft: draftBinding,
                            focused: $composerFocused, canSend: canSend, sendDraft: sendDraft)
    }

    private var batchLimit: String? {
        guard let lane = selectedLane else { return nil }
        if let reply = replyDraft, lane.threadedReplies != true || reply.target.lane != lane.id || reply.revision != lane.revision {
            return "This recipient can’t accept the selected reply. Cancel the reply to start a new message."
        }
        guard !draftAttachments.isEmpty else { return nil }
        if lane.attachments != true || draftAttachments.contains(where: { lane.attachmentKinds?.contains($0.kind) == false }) {
            return "Remove unsupported attachments to send to \(lane.name)."
        }
        // Owner request: up to 20 attachments; enforce the destination's
        // negotiated per-message cap before import/send.
        guard draftAttachments.count > lane.attachmentLimit else { return nil }
        return "\(lane.name) accepts up to \(lane.attachmentLimit) attachments per message. Remove extra items to send."
    }

    private var canSend: Bool {
        (client != nil || Self.uiFixtureLanes != nil) && selectedLane != nil && batchLimit == nil && !importing.contains(selectedScope) &&
            (!draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !draftAttachments.isEmpty)
    }

    private var composerBackground: Color {
        #if os(iOS)
        Color(uiColor: .secondarySystemBackground)
        #else
        Color(nsColor: .underPageBackgroundColor)
        #endif
    }

    private func refreshLanes() async {
        guard !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        if let fixture = Self.uiFixtureLanes {
            if origin.isEmpty {
                let fixtureSession = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_SESSION"]
                origin = "https://ui-fixture-\(Self.outgoingRegressionRun ?? fixtureSession ?? UUID().uuidString.lowercased()).invalid"
                for lane in fixture {
                    messagesByLane[lane.id] = Self.outgoingRegressionRun == nil ? [] : loadMessages(laneID: lane.id)
                }
                if Self.outgoingRegressionRun != nil {
                    restoreThread()
                    outgoingFixtureStep = UserDefaults.standard.integer(forKey: outgoingFixtureKey + ".step")
                    outgoingFixtureSends = UserDefaults.standard.integer(forKey: outgoingFixtureKey + ".sends")
                }
                if ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_REPLY_THREAD"] == "1" {
                    let target = ChatReplyTarget(lane: "instinct", kind: "reply_id", id: "fixture-reply-1")
                    let duplicate = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_DUPLICATE_PARENT"] == "1"
                    let replySeed: [LaneMessage] = [
                        LaneMessage(id: UUID(), laneID: "instinct", text: "Parent question", createdAt: Date(timeIntervalSince1970: 1000),
                                    delivery: .replied, reply: "Parent answer", replyMedia: [],
                                    messageID: "fixture-msg-1", replyID: "fixture-reply-1"),
                        LaneMessage(id: UUID(), laneID: "instinct", text: "Unrelated later message", createdAt: Date(timeIntervalSince1970: 1020),
                                    delivery: .replied, reply: "Unrelated answer", replyMedia: [],
                                    messageID: "fixture-msg-2", replyID: duplicate ? "fixture-reply-1" : "fixture-reply-2"),
                        LaneMessage(id: UUID(), laneID: "instinct", text: "Child follow-up", createdAt: Date(timeIntervalSince1970: 1040),
                                    delivery: .waiting, reply: nil, replyMedia: [],
                                    messageID: "fixture-msg-3", replyID: nil,
                                    inReplyTo: ReplyDraft(target: target, label: "Parent answer", revision: nil))
                    ]
                    // Merge persisted session sends so a fixture relaunch keeps them, like the real store.
                    let seededMsgIDs = Set(replySeed.compactMap(\.messageID))
                    messagesByLane["instinct"] = replySeed + loadMessages(laneID: "instinct").filter {
                        $0.messageID.map { !seededMsgIDs.contains($0) } ?? true
                    }
                }
                if Self.chatLinkFixture {
                    messagesByLane["instinct"] = [LaneMessage(
                        id: UUID(), laneID: "instinct", text: "Read (https://example.invalid/message).",
                        createdAt: Date(), delivery: .replied,
                        reply: "See https://example.invalid/reply! Leave file:///tmp/demo as text.", replyMedia: []
                    )]
                }
            }
            lanes = fixture
            connectionStatus = "Fixture destinations · local only"
            return
        }
        let discovery = laneDiscovery.begin()
        guard let next = InstinctChatClient.paired() else {
            client = nil
            launchPairing = nil
            setStartupScope(nil)
            replyLinkSession.bind(nil)
            lanes = []
            messagesByLane = [:]
            connectionStatus = "Pair this device to see available assistants."
            return
        }
        let nextOrigin = next.origin
        let requestedPairing = next.currentReplyPairing
        replyLinkSession.bind(next.currentReplyPairing)
        if origin != nextOrigin || launchPairing != requestedPairing {
            client = nil
            origin = nextOrigin
            launchPairing = requestedPairing
            messagesByLane = [:]
            threadStoreGeneration &+= 1
            threadStore = ThreadStore()
            threadLoadedKey = nil
            let cached = UserDefaults.standard.data(forKey: "mairon.destinations." + origin)
            let prior = cached.flatMap { try? JSONDecoder().decode([ChatLane].self, from: $0) } ?? []
            let cachedLane = prior.first { $0.id == "instinct" }
            let scope = ConversationStartupScope(origin: nextOrigin, pairing: requestedPairing, revision: cachedLane?.revision)
            setStartupScope(scope)
            // Paint only this exact pairing's cold snapshot. Cached lane metadata grants no send authority.
            lanes = prior.filter { $0.id == "instinct" && scope != nil }.map {
                ChatLane(id: $0.id, name: $0.name, kind: $0.kind, online: false,
                         attachments: $0.attachments, multipleAttachments: $0.multipleAttachments, maxAttachments: $0.maxAttachments, revision: $0.revision, attachmentKinds: $0.attachmentKinds, threadedReplies: $0.threadedReplies, appHistory: $0.appHistory,
                         accountName: $0.accountName, accountEmail: $0.accountEmail)
            }
        }
        do {
            let available = try await next.lanes()
            guard !Task.isCancelled, laneDiscovery.isCurrent(discovery),
                  InstinctChatClient.paired()?.origin == nextOrigin,
                  next.currentReplyPairing == requestedPairing else { return }
            let revision = available.first { $0.id == "instinct" }?.revision
            setStartupScope(ConversationStartupScope(origin: nextOrigin, pairing: requestedPairing, revision: revision))
            client = next
            lanes = available
            UserDefaults.standard.set(try? JSONEncoder().encode(available), forKey: "mairon.destinations." + origin)
            for lane in available where messagesByLane[lane.id] == nil {
                messagesByLane[lane.id] = loadMessages(laneID: lane.id)
            }
            connectionStatus = "Connected"
            savedHistoryRefresh &+= 1
            restoreLaneMessages()
            migrateLegacyInstinctHistory()
            recheckPendingMessages()
            flushQueuedMessages()
        } catch {
            guard !Task.isCancelled, laneDiscovery.isCurrent(discovery),
                  InstinctChatClient.paired()?.origin == nextOrigin,
                  next.currentReplyPairing == requestedPairing else { return }
            // A cold cached read must not grant a network writer. An already validated client may stay offline.
            lanes = lanes.map {
                ChatLane(id: $0.id, name: $0.name, kind: $0.kind, online: false,
                         attachments: $0.attachments, multipleAttachments: $0.multipleAttachments, maxAttachments: $0.maxAttachments, revision: $0.revision, attachmentKinds: $0.attachmentKinds, threadedReplies: $0.threadedReplies, appHistory: $0.appHistory,
                         accountName: $0.accountName, accountEmail: $0.accountEmail)
            }
            connectionStatus = "Offline. Messages remain queued for their selected recipient."
            persistMessages()
        }
    }

    private func reconnectWhileQueued() async {
        while !Task.isCancelled {
            do { try await Task.sleep(for: .seconds(15)) }
            catch { return }
            let coldReaderNeedsLane = scenePhase == .active && client == nil && startupScope != nil
            guard coldReaderNeedsLane || messagesByLane.values.contains(where: { $0.contains(where: { $0.delivery == .queued }) }) else {
                continue
            }
            await refreshLanes()
        }
    }

    private func selectLane(_ laneID: String) {
        guard lanes.contains(where: { $0.id == laneID }) else { return }
        UserDefaults.standard.set(draft, forKey: draftKey)
        if selectedLaneID != laneID { invalidateEarlierVisit() }
        selectedLaneID = laneID
        restoreLaneMessages()
    }

    private func selectSavedHistory(_ show: Bool) {
        guard showSavedHistory != show else { return }
        // Advance at the actual pane transition, not at a later render or task callback.
        invalidateEarlierVisit()
        showSavedHistory = show
    }

    private func invalidateEarlierVisit() {
        // Lane or pane A→B→A can recreate the same scope/revision/cursor.
        earlierVisitGeneration &+= 1
        threadLoadingEarlier = false
        threadNotice = nil
        readerAnchor.invalidate()
    }

    private func restoreLaneMessages() {
        guard !origin.isEmpty else { draft = ""; liveDraftScope = nil; return }
        // The verified snapshot is already visible. Legacy fallback and file metadata stay behind lane validation.
        if client == nil, startupScope != nil { return }
        if messagesByLane[selectedLaneID] == nil { messagesByLane[selectedLaneID] = loadMessages(laneID: selectedLaneID) }
        persistMessages(messages, laneID: selectedLaneID)
        guard ConversationEditorRefreshPolicy.shouldHydrate(focused: composerFocused,
                liveScope: liveDraftScope, requestedScope: draftKey) else { return }
        liveDraftScope = draftKey
        draft = UserDefaults.standard.string(forKey: draftKey) ?? ""
        replyDraft = UserDefaults.standard.data(forKey: replyKey).flatMap { try? JSONDecoder().decode(ReplyDraft.self, from: $0) }
        restoreDraftAttachments(selectedScope)
    }

    private func restoreDraftAttachments(_ scope: AttachmentScope) {
        let key = ThreadAttachmentStore.metadataKey(scope: scope, purpose: "draft")
        guard let data = UserDefaults.standard.data(forKey: key),
              let saved = try? JSONDecoder().decode([ThreadAttachment].self, from: data) else {
            attachmentsByDraftKey[key] = []
            return
        }
        attachmentsByDraftKey[key] = saved
        if saved.contains(where: { !ThreadAttachmentStore.contains($0, scope: scope) }) {
            uploadNoticeByLane[scope.laneID] = "A saved attachment is unavailable. Remove it and attach it again."
        }
    }

    private func saveDraftAttachments(_ attachments: [ThreadAttachment], scope: AttachmentScope) {
        let key = ThreadAttachmentStore.metadataKey(scope: scope, purpose: "draft")
        attachmentsByDraftKey[key] = attachments
        if let data = try? JSONEncoder().encode(attachmentsByDraftKey[key]) {
            UserDefaults.standard.set(data, forKey: key)
        }
    }

    private func addDraftAttachment(_ scope: AttachmentScope, _ batch: [ThreadAttachment]) {
        let key = ThreadAttachmentStore.metadataKey(scope: scope, purpose: "draft")
        let current = attachmentsByDraftKey[key] ?? []
        let next = current + batch
        guard origin == scope.origin,
              let lane = lanes.first(where: { $0.id == scope.laneID }),
              // Owner request: up to 20 attachments; enforce the destination's
              // negotiated per-message cap before import/send.
              next.count <= lane.attachmentLimit else {
            for file in batch { ThreadAttachmentStore.remove(file, scope: scope) }
            if origin == scope.origin { uploadNoticeByLane[scope.laneID] = "Couldn’t add these attachments to this recipient." }
            return
        }
        saveDraftAttachments(next, scope: scope)
        uploadNoticeByLane[scope.laneID] = nil
    }

    private func removeDraftAttachment(_ scope: AttachmentScope, _ attachment: ThreadAttachment) {
        let key = ThreadAttachmentStore.metadataKey(scope: scope, purpose: "draft")
        let current = attachmentsByDraftKey[key] ?? []
        saveDraftAttachments(current.filter { $0.id != attachment.id }, scope: scope)
    }

    private func migrateLegacyInstinctHistory() {
        guard !origin.isEmpty else { return }
        let defaults = UserDefaults.standard
        let marker = "mairon.threads.legacyImported.\(origin)"
        guard !defaults.bool(forKey: marker) else { return }
        let legacyKey = "mairon.chat.\(origin)"
        guard let data = defaults.data(forKey: legacyKey) else {
            defaults.set(true, forKey: marker)
            return
        }
        guard let legacy = try? JSONDecoder().decode([LegacyChatLine].self, from: data) else { return }
        let threadKey = persistenceKey(for: "instinct")
        if let stored = defaults.data(forKey: threadKey),
           (try? JSONDecoder().decode([LaneMessage].self, from: stored)) == nil { return }
        var imported = loadMessages(laneID: "instinct")
        var known = Set(imported.map(\.id))
        let byTurn = Dictionary(grouping: legacy.filter { !$0.isUser }, by: \.turnID)
        let baseTime = Date().addingTimeInterval(-Double(legacy.count))
        for (index, userLine) in legacy.enumerated() where userLine.isUser {
            guard known.insert(userLine.turnID).inserted else { continue }
            let answer = byTurn[userLine.turnID]?.last
            let answerText = answer?.text.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let oldUncertain = answerText == "Delivery status is uncertain. Check Instinct before sending again."
            let hasReply = !answerText.isEmpty && !oldUncertain
            let uncertain = !hasReply
            imported.append(LaneMessage(
                id: userLine.turnID,
                laneID: "instinct",
                text: userLine.text,
                createdAt: baseTime.addingTimeInterval(Double(index) * 0.001),
                delivery: hasReply ? .replied : .uncertain,
                reply: hasReply ? answerText : nil,
                replyMedia: [],
                statusNote: uncertain
                    ? "Earlier chat may have been sent. Check its status before retrying."
                    : nil
            ))
        }
        imported.sort { $0.createdAt < $1.createdAt }
        messagesByLane["instinct"] = imported
        persistMessages(imported, laneID: "instinct")
        defaults.set(true, forKey: marker)
    }

    private func loadMessages(laneID: String) -> [LaneMessage] {
        guard let data = UserDefaults.standard.data(forKey: persistenceKey(for: laneID)),
              let saved = try? JSONDecoder().decode([LaneMessage].self, from: data) else { return [] }
        return saved.map { item in
            guard item.delivery == .sending else { return item }
            var recovered = item
            recovered.delivery = .uncertain
            recovered.statusNote = "App closed while sending. Check delivery before retrying."
            return recovered
        }.sorted { $0.createdAt < $1.createdAt }
    }

    private func persistMessages() {
        persistMessages(messages, laneID: selectedLaneID)
    }

    private func persistenceKey(for laneID: String) -> String {
        "mairon.threads.\(origin).\(laneID)"
    }

    private func persistMessages(_ value: [LaneMessage], laneID: String) {
        guard !origin.isEmpty,
              let data = try? JSONEncoder().encode(value) else { return }
        UserDefaults.standard.set(data, forKey: persistenceKey(for: laneID))
    }

    private func mutateMessages(laneID: String, _ change: (inout [LaneMessage]) -> Void) {
        var values = messagesByLane[laneID] ?? loadMessages(laneID: laneID)
        change(&values)
        messagesByLane[laneID] = values
        persistMessages(values, laneID: laneID)
    }

    private func sendDraft() {
        let originalText = draft
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        let attachment = draftAttachments.first ?? (Self.outgoingRegressionRun?.hasSuffix("-mixed") == true
            ? ThreadAttachment(name: "fixture.txt", kind: "file", byteCount: 8) : nil)
        guard canSend, let lane = selectedLane else { return }
        guard attachment == nil || lane.attachments == true else {
            uploadNoticeByLane[lane.id] = "This assistant does not support attachments. Choose a supported lane."
            return
        }
        let scope = selectedScope
        draft = ""
        UserDefaults.standard.set("", forKey: draftKey)
        let message = LaneMessage(id: UUID(), laneID: lane.id, text: text,
                                  createdAt: Date(), delivery: .queued,
                                  reply: nil, replyMedia: [],
                                  statusNote: lane.online ? nil : "Queued · \(lane.name) is offline",
                                  attachment: attachment, revision: lane.revision,
                                  additionalAttachments: Array(draftAttachments.dropFirst()), inReplyTo: replyDraft)
        #if os(iOS)
        foregroundSubmission = lane.online ? ForegroundSubmission(id: message.id, origin: origin, lane: lane.id,
            revision: lane.revision, pairing: composerPairingNonce, originalText: originalText) : nil
        #endif
        selectReply(nil)
        if attachment != nil { saveDraftAttachments([], scope: scope) }
        mutateMessages(laneID: lane.id) { $0.append(message) }
        ownSendTick += 1
        #if MAIRON_UI_TEST_FIXTURES
        if let dir = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_RELEASE_DIR"], !dir.isEmpty {
            FileManager.default.createFile(atPath: dir + "/local-turn-id", contents: Data(message.id.uuidString.utf8))
        }
        #endif
        persistMessages()
        #if MAIRON_UI_TEST_FIXTURES
        if Self.uiFixtureLanes != nil, let outcome = ProcessInfo.processInfo.environment["MAIRON_UI_KEYBOARD_OUTCOME"] {
            if outcome == "accepted" { outgoingFixtureAck(message, state: "pending") }
            if outcome == "not-sent" {
                markForegroundFailure(message, origin: origin, note: "Fixture: Nothing was sent.")
            }
            return
        }
        #endif
        if Self.outgoingRegressionRun != nil {
            outgoingFixtureSends += 1
            UserDefaults.standard.set(outgoingFixtureSends, forKey: outgoingFixtureKey + ".sends")
            UserDefaults.standard.set(message.id.uuidString.lowercased(), forKey: outgoingFixtureKey + ".uuid")
            outgoingFixtureAck(message, state: "pending")
            composerFocused = false
            return
        }
        // The keyboard stays up until the relay accepts the send; see send(_:).
        if lane.online { flushQueuedMessages() }
    }

    private func ownsForegroundComposer(_ item: LaneMessage, origin expectedOrigin: String) -> Bool {
        guard let record = foregroundSubmission else { return false }
        return record.id == item.id && record.origin == expectedOrigin && origin == expectedOrigin
            && record.lane == item.laneID && selectedLaneID == item.laneID
            && record.revision == selectedLane?.revision && record.pairing == composerPairingNonce
            && draft.isEmpty && replyDraft == nil && draftAttachments.isEmpty
    }

    @discardableResult
    private func markForegroundFailure(_ item: LaneMessage, origin expectedOrigin: String, note: String) -> Bool {
        guard origin == expectedOrigin else { return false }
        let effect = ForegroundChatSendDecision.effect(confirmation: .notSent,
                                                       ownsComposer: ownsForegroundComposer(item, origin: expectedOrigin))
        update(item.id, laneID: item.laneID) { $0.delivery = .failed; $0.statusNote = note }
        guard effect == .restore, let record = foregroundSubmission else { return false }
        foregroundSubmission = nil
        // The failed outbox record is non-dispatchable before restoring the draft.
        // Preserve attachment files; move their references, not copies, back into the composer.
        draft = record.originalText
        UserDefaults.standard.set(draft, forKey: draftKey)
        selectReply(item.inReplyTo)
        saveDraftAttachments(item.files, scope: selectedScope)
        uploadNoticeByLane[item.laneID] = note
        mutateMessages(laneID: item.laneID) { $0.removeAll(where: { $0.id == item.id }) }
        return true
    }

    private func cancelQueued(_ id: UUID) {
        guard let item = messages.first(where: { $0.id == id && $0.delivery == .queued }) else { return }
        mutateMessages(laneID: selectedLaneID) { values in
            values.removeAll { $0.id == id && $0.delivery == .queued }
        }
        for attachment in item.files {
            ThreadAttachmentStore.remove(attachment, scope: AttachmentScope(origin: origin, laneID: item.laneID))
        }
    }

    private func cancelAttachmentPreparation(_ item: LaneMessage) {
        guard item.delivery == .sending,
              item.attachment != nil,
              !dispatchedAttachmentIDs.contains(item.id) else { return }
        attachmentTasks[item.id]?.cancel()
        mutateMessages(laneID: item.laneID) { values in values.removeAll { $0.id == item.id } }
        for attachment in item.files {
            ThreadAttachmentStore.remove(attachment, scope: AttachmentScope(origin: origin, laneID: item.laneID))
        }
    }

    private func removeFailedMessage(_ item: LaneMessage) {
        guard item.delivery == .failed else { return }
        mutateMessages(laneID: item.laneID) { values in values.removeAll { $0.id == item.id } }
        for attachment in item.files {
            ThreadAttachmentStore.remove(attachment, scope: AttachmentScope(origin: origin, laneID: item.laneID))
        }
    }

    /// Handler fixture only (never a real relay): MAIRON_UI_FIXTURE_SEND = accept | notsent | uncertain.
    private static var fixtureSendMode: String? {
        #if MAIRON_UI_TEST_FIXTURES
        return uiFixtureLanes == nil ? nil : ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_SEND"]
        #else
        return nil
        #endif
    }

    private func flushQueuedMessages() {
        guard client != nil || Self.fixtureSendMode != nil else { return }
        for lane in lanes where lane.online {
            let laneMessages = messagesByLane[lane.id] ?? loadMessages(laneID: lane.id)
            if messagesByLane[lane.id] == nil {
                messagesByLane[lane.id] = laneMessages
                persistMessages(laneMessages, laneID: lane.id)
            }
            let queued = laneMessages.filter { $0.laneID == lane.id && $0.delivery == .queued }
            guard !laneMessages.contains(where: { $0.delivery == .sending }) else { continue }
            for item in queued.prefix(1) where sendingIDs.insert(item.id).inserted {
                update(item.id, laneID: item.laneID) {
                    $0.delivery = .sending
                    $0.statusNote = nil
                }
                send(item, using: client, expectedOrigin: origin, laneName: lane.name)
            }
        }
    }

    private func send(_ item: LaneMessage, using client: InstinctChatClient?,
                      expectedOrigin: String, laneName: String) {
        let task = Task {
            defer {
                sendingIDs.remove(item.id)
                attachmentTasks[item.id] = nil
                dispatchedAttachmentIDs.remove(item.id)
                if origin == expectedOrigin { flushQueuedMessages() }
            }
            if let target = item.inReplyTo,
               target.target.lane != item.laneID || !lanes.contains(where: {
                   $0.id == item.laneID && $0.threadedReplies == true && $0.revision == target.revision
               }) {
                markForegroundFailure(item, origin: expectedOrigin,
                                          note: "The selected reply target is unavailable. Nothing was sent.")
                return
            }
            var uploads: [ChatUpload] = []
            if !item.files.isEmpty {
                guard let lane = lanes.first(where: { $0.id == item.laneID }),
                      // Owner request: up to 20 attachments; enforce the destination's
                      // negotiated per-message cap before import/send.
                      item.files.count <= lane.attachmentLimit,
                      item.files.allSatisfy({ lane.attachmentKinds?.contains($0.kind) != false }) else {
                    markForegroundFailure(item, origin: expectedOrigin,
                                          note: "This recipient no longer supports these attachments. Nothing was sent.")
                    return
                }
                guard origin == expectedOrigin else { return }
                update(item.id, laneID: item.laneID) {
                    $0.statusNote = "Preparing \(item.fileSummary)…"
                }
                do {
                    uploads = try await Task.detached(priority: .userInitiated) {
                        let scope = AttachmentScope(origin: expectedOrigin, laneID: item.laneID)
                        return try ThreadAttachmentStore.uploads(item.files, scope: scope)
                    }.value
                } catch {
                    if Task.isCancelled { return }
                    guard origin == expectedOrigin else { return }
                    markForegroundFailure(item, origin: expectedOrigin,
                                          note: "An attachment is unavailable. Remove and attach again.")
                    return
                }
                guard !Task.isCancelled, origin == expectedOrigin else { return }
                dispatchedAttachmentIDs.insert(item.id)
                update(item.id, laneID: item.laneID) {
                    $0.statusNote = "Uploading \(item.fileSummary)…"
                }
            }
            #if MAIRON_UI_TEST_FIXTURES
            if let mode = Self.fixtureSendMode {
                try? await Task.sleep(nanoseconds: mode == "delayed" ? 5_000_000_000 : 1_500_000_000)
                update(item.id, laneID: item.laneID) {
                    switch mode {
                    case "accept", "delayed": $0.delivery = .waiting
                    case "uncertain":
                        $0.delivery = .uncertain
                        $0.statusNote = "Delivery uncertain. Check status before retrying."
                    default:
                        $0.delivery = .failed
                        $0.statusNote = "Recipient or request changed. Review the destination before sending."
                    }
                }
                if (mode == "accept" || mode == "delayed"), ownsForegroundComposer(item, origin: expectedOrigin) {
                    foregroundSubmission = nil
                    composerFocused = false
                }
                if mode == "notsent" {
                    markForegroundFailure(item, origin: expectedOrigin, note: "Fixture: Nothing was sent.")
                }
                return
            }
            #endif
            guard let client else { return }
            do {
                let turn = try await client.send(id: item.id, text: item.text,
                                                 lane: item.laneID, attachments: uploads, revision: item.revision, replyTo: item.inReplyTo?.target)
                guard origin == expectedOrigin else { return }
                apply(turn, laneID: item.laneID, origin: expectedOrigin)
                if turn.state != "replied" {
                    startPolling(id: item.id, laneID: item.laneID, client: client, origin: expectedOrigin)
                }
            } catch InstinctClientError.server(409) {
                guard origin == expectedOrigin else { return }
                update(item.id, laneID: item.laneID) {
                    $0.delivery = .failed
                    $0.statusNote = "Recipient or request changed. Review the destination before sending."
                }
            } catch InstinctClientError.notSent {
                guard origin == expectedOrigin else { return }
                if ownsForegroundComposer(item, origin: expectedOrigin) {
                    markForegroundFailure(item, origin: expectedOrigin, note: "Nothing was sent. \(laneName) is offline.")
                } else {
                    update(item.id, laneID: item.laneID) {
                        $0.delivery = .queued
                        $0.statusNote = "Queued · \(laneName) is offline"
                    }
                }
                setLaneOnline(laneID: item.laneID, online: false)
            } catch InstinctClientError.server(422) {
                guard origin == expectedOrigin else { return }
                update(item.id, laneID: item.laneID) {
                    $0.delivery = .failed
                    $0.statusNote = item.inReplyTo == nil ? "This assistant does not support this attachment. Nothing was sent." : "This recipient can’t accept that reply. Nothing was sent."
                }
            } catch {
                guard origin == expectedOrigin else { return }
                update(item.id, laneID: item.laneID) {
                    $0.delivery = .uncertain
                    $0.statusNote = "Delivery uncertain. Check status before retrying."
                }
                startPolling(id: item.id, laneID: item.laneID, client: client, origin: expectedOrigin)
            }
        }
        if item.attachment != nil { attachmentTasks[item.id] = task }
    }

    private func recheckPendingMessages() {
        guard let client else { return }
        for laneMessages in messagesByLane.values {
            for message in laneMessages where message.delivery == .waiting || message.delivery == .uncertain {
                startPolling(id: message.id, laneID: message.laneID, client: client, origin: origin)
            }
        }
    }

    private func startPolling(id: UUID, laneID: String, client: InstinctChatClient,
                              origin expectedOrigin: String) {
        guard polling.insert(id).inserted else { return }
        Task {
            defer { polling.remove(id) }
            let baseDelay = laneID == "instinct" ? 0.5 : 3.0
            let maximumDelay = laneID == "instinct" ? 8.0 : 30.0
            var delay = baseDelay
            while !Task.isCancelled, scenePhase == .active, origin == expectedOrigin {
                do { try await Task.sleep(for: .seconds(delay)) } catch { return }
                guard origin == expectedOrigin, scenePhase == .active,
                      messagesByLane[laneID]?.contains(where: { $0.id == id && $0.delivery != .replied }) == true
                else { return }
                switch await checkStatus(for: id, laneID: laneID, schedulePolling: false) {
                case .replied: return
                case .pending: delay = baseDelay
                case .failed: delay = min(maximumDelay, max(baseDelay, delay * 2))
                }
            }
        }
    }

    private func checkStatus(for id: UUID, laneID: String,
                             schedulePolling: Bool = true) async -> LaneStatusCheck {
        guard let client else { return .failed }
        let expectedOrigin = origin
        do {
            let turn = try await client.status(id: id, lane: laneID)
            guard origin == expectedOrigin else { return .failed }
            apply(turn, laneID: laneID, origin: expectedOrigin)
            if turn.state == "replied" { return .replied }
            if schedulePolling {
                startPolling(id: id, laneID: laneID, client: client, origin: expectedOrigin)
            }
            return .pending
        } catch {
            guard origin == expectedOrigin else { return .failed }
            update(id, laneID: laneID) {
                if $0.delivery != .replied { $0.statusNote = "Checking again when connected. No resend." }
            }
            return .failed
        }
    }

    private func apply(_ turn: ChatTurn, laneID: String, origin expectedOrigin: String) {
        guard origin == expectedOrigin, turn.lane == nil || turn.lane == laneID else { return }
        let existing = messagesByLane[laneID]?.first(where: { $0.id == turn.id })
        guard let existing, existing.text == turn.text else { return }
        update(turn.id, laneID: laneID) { message in
            guard message.delivery != .replied, message.text == turn.text else { return }
            message.messageID = turn.messageID ?? message.messageID
            message.replyID = turn.replyID ?? message.replyID
            switch turn.state {
            case "replied":
                message.delivery = .replied
                message.reply = turn.reply
                message.replyMedia = turn.media ?? []
                message.statusNote = nil
            case "pending":
                message.delivery = .waiting
                message.statusNote = nil
            case "uncertain":
                guard message.delivery != .waiting else { return }
                message.delivery = .uncertain
                message.statusNote = "Delivery uncertain. Check status before retrying."
            default: break
            }
        }
        if turn.state == "pending" || turn.state == "replied" {
            if ForegroundChatSendDecision.effect(confirmation: .accepted,
                                                 ownsComposer: ownsForegroundComposer(existing, origin: expectedOrigin)) == .dismiss {
                foregroundSubmission = nil
                composerFocused = false
            }
            for file in existing.files {
                ThreadAttachmentStore.remove(file, scope: AttachmentScope(origin: expectedOrigin, laneID: laneID))
            }
        }
    }

    private func update(_ id: UUID, laneID: String, change: (inout LaneMessage) -> Void) {
        mutateMessages(laneID: laneID) { values in
            guard let index = values.firstIndex(where: { $0.id == id }) else { return }
            change(&values[index])
        }
    }

    private func setLaneOnline(laneID: String, online: Bool) {
        guard let index = lanes.firstIndex(where: { $0.id == laneID }) else { return }
        lanes[index] = ChatLane(id: lanes[index].id, name: lanes[index].name,
                                kind: lanes[index].kind, online: online,
                                attachments: lanes[index].attachments, multipleAttachments: lanes[index].multipleAttachments, maxAttachments: lanes[index].maxAttachments, revision: lanes[index].revision, attachmentKinds: lanes[index].attachmentKinds, threadedReplies: lanes[index].threadedReplies,
                                accountName: lanes[index].accountName, accountEmail: lanes[index].accountEmail)
    }
}

/// UI-test only relay: a fixed conversation served through the same cursor contract as the real one.
private enum UIFixtureThread {
    private static let turn = "0a1b2c3d-0000-4000-8000-000000000001"
    private static let base = 1_700_000_000_000

    private static let earlier = [
        ThreadItem(guid: "fx-old-1", ts: base, fromMe: false, text: "Earlier note typed on my phone"),
        ThreadItem(guid: "fx-old-2", ts: base + 1000, fromMe: true, text: "Earlier message from my watch")
    ]

    private static let latest = [
        ThreadItem(guid: "fx-mairon", ts: base + 10_000, fromMe: true, text: "Question sent by Mairon",
                   origin: "mairon", turn: ThreadTurnRef(id: turn, state: "replied")),
        ThreadItem(guid: "fx-between", ts: base + 10_500, text: "Between note typed in Messages"),
        ThreadItem(guid: "fx-answer", ts: base + 11_000, text: "Answer from Instinct",
                   turn: ThreadTurnRef(state: "replied", answers: turn), track: "bd-abc1"),
        ThreadItem(guid: "fx-external", ts: base + 12_000, text: "Typed directly in Messages",
                   replyTo: ThreadQuote(guid: "fx-mairon", excerpt: "Question sent by Mairon"),
                   reactions: [ThreadReaction(type: "like", fromMe: true, ts: base + 12_500),
                               ThreadReaction(type: "like", fromMe: false, ts: base + 12_600)]),
        ThreadItem(guid: "fx-device", ts: base + 13_000, fromMe: true, text: "Sent from another device", edited: true),
        ThreadItem(guid: "fx-gone", ts: base + 14_000, text: nil, retracted: true)
    ]

    private static let linkRows = [
        ThreadItem(guid: "fx-link-reply", ts: base + 15_000, text: "Synced reply: https://example.invalid/reply"),
        ThreadItem(guid: "fx-link-truncated", ts: base + 16_000, text: "Truncated https://example.invalid/truncated", truncated: true)
    ]

    private static let uncertain = ThreadItem(
        guid: "fx-uncertain", ts: base + 15_000, fromMe: true, text: "Unconfirmed message from Mairon",
        origin: "mairon", turn: ThreadTurnRef(id: "0a1b2c3d-0000-4000-8000-000000000002", state: "uncertain")
    )

    static func serve(_ request: ThreadRequest, includeLinks: Bool, includeUncertain: Bool) -> ThreadPage {
        let top = "v3:20:0000000000000000"
        switch request.kind {
        case .before:
            return ThreadPage(items: earlier, hasEarlier: false, epoch: "fixture")
        case .after:
            return ThreadPage(items: [], nextAfter: top, epoch: "fixture")
        case .newest, .anchor:
            let items = latest + (includeLinks ? linkRows : []) + (includeUncertain ? [uncertain] : [])
            return ThreadPage(items: items, nextAfter: top, prevBefore: "v3:10:0000000000000000",
                              hasEarlier: true, epoch: "fixture")
        }
    }
}

#if MAIRON_UI_TEST_FIXTURES
private actor UIFixtureRecoveringThread {
    private var forwardRequests = 0
    private let initial = "v3:20:0000000000000000"
    private let recovered = "v3:21:0000000000000000"

    func serve(_ request: ThreadRequest) async throws -> ThreadPage {
        let epoch = "recovering-fixture"
        switch request.kind {
        case .newest, .anchor:
            return ThreadPage(items: [ThreadItem(guid: "recovery-latest", ts: 2000,
                                                 text: "Latest cached fixture reply")],
                              nextAfter: initial, prevBefore: "v3:10:0000000000000000",
                              hasEarlier: true, epoch: epoch)
        case .after:
            forwardRequests += 1
            if forwardRequests == 1 {
                try await Task.sleep(for: .seconds(7))
                throw InstinctClientError.threadUnsupported
            }
            if forwardRequests == 2 {
                try await Task.sleep(for: .seconds(3))
                // Wrong-cursor recovery must fail this regression test (.claude/skills/tdd-evidence-workflow/SKILL.md:19).
                guard request.after == initial else { throw InstinctClientError.threadInvalid }
                return ThreadPage(items: [ThreadItem(guid: "recovery-new", ts: 3000,
                                                     text: "Recovered fixture reply")],
                                  nextAfter: recovered, epoch: epoch)
            }
            try await Task.sleep(for: .seconds(2))
            return ThreadPage(items: [], nextAfter: recovered, epoch: epoch)
        case .before:
            return ThreadPage(items: [ThreadItem(guid: "recovery-older", ts: 1000,
                                                 text: "Earlier fixture reply")], epoch: epoch)
        }
    }
}

/// UI-test only: synthetic rows m101...m120, then one forward row per release file the XCUITest writes.
private actor UIFixtureScrollThread {
    private var forwardRequests = 0
    private var visitPrependRequests = 0
    private let visitPrepend = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_VISIT_PREPEND"]
    private let dir = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_RELEASE_DIR"] ?? ""
    private let base = 1_700_100_000_000
    private let epoch = "scroll-fixture"
    private let restart = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_RESTART_WHILE_HELD"] == "1"
    private let quote = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_QUOTE_WHILE_HELD"] == "1"
    private var fixtureEpoch = "scroll-fixture"
    private let holdBefore = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_HOLD_BEFORE"] == "1"
    private let tallOldest = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_TALL_OLDEST"] == "1"
    private let promoteLocal = ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_PROMOTE_LOCAL"] == "1"

    private func row(_ n: Int) -> ThreadItem {
        let filler = (n == 101 && tallOldest)
            ? " " + Array(repeating: "tall synthetic filler line for the oldest row.", count: 60).joined(separator: " ")
            : ""
        return ThreadItem(guid: "m\(n)", ts: base + n * 1000, fromMe: n % 2 == 0,
                          text: "Synthetic row m\(n)" + filler,
                          replyTo: quote && n == 104 ? ThreadQuote(guid: "m115", excerpt: "Jump to fixture row 115") : nil)
    }

    func serve(_ request: ThreadRequest) async throws -> ThreadPage {
        switch request.kind {
        case .newest, .anchor:
            if restart, fixtureEpoch != epoch {
                return ThreadPage(items: [row(220)], nextAfter: "v3:40:0000000000000000", epoch: fixtureEpoch)
            }
            return ThreadPage(items: (101...120).map(row), nextAfter: "v3:20:0000000000000000",
                              prevBefore: "v3:10:0000000000000000", hasEarlier: true, epoch: epoch)
        case .before:
            if let visitPrepend, !dir.isEmpty {
                visitPrependRequests += 1
                let n = visitPrependRequests
                let cursor = request.before ?? "missing"
                try cursor.write(to: URL(fileURLWithPath: dir).appendingPathComponent("visit-before-\(n)"), atomically: true, encoding: .utf8)
                while !FileManager.default.fileExists(atPath: dir + "/release-visit-before-\(n)") {
                    try await Task.sleep(for: .milliseconds(100))
                }
                if n == 1 && visitPrepend == "error" { throw InstinctClientError.threadInvalid }
                let lo = n == 1 ? 81 : 91
                return ThreadPage(items: (lo...101).map(row), hasEarlier: false, epoch: epoch)
            }
            if restart && !dir.isEmpty {
                FileManager.default.createFile(atPath: dir + "/started-before", contents: Data())
            }
            // Overlaps the existing oldest row m101 with identical content on purpose.
            while holdBefore && !dir.isEmpty && !FileManager.default.fileExists(atPath: dir + "/release-before") {
                try await Task.sleep(for: .milliseconds(100))
            }
            return ThreadPage(items: (91...101).map(row), hasEarlier: false, epoch: epoch)
        case .after:
            forwardRequests += 1
            let n = forwardRequests
            if restart && !dir.isEmpty {
                if n == 1 {
                    while !FileManager.default.fileExists(atPath: dir + "/release-1") {
                        try await Task.sleep(for: .milliseconds(100))
                    }
                    fixtureEpoch = "scroll-fixture-restarted"
                    return ThreadPage(items: [], epoch: fixtureEpoch)
                }
                // Do not repair a bad clear in the UI before the held-page assertion.
                try await Task.sleep(for: .seconds(30))
                return ThreadPage(items: [], epoch: fixtureEpoch)
            }
            guard n <= 2, !dir.isEmpty else {
                try await Task.sleep(for: .seconds(2))
                return ThreadPage(items: [], nextAfter: "v3:\(20 + 2):0000000000000000", epoch: epoch)
            }
            while !FileManager.default.fileExists(atPath: dir + "/release-\(n)") {
                try await Task.sleep(for: .milliseconds(100))
            }
            var item = row(120 + n)
            if promoteLocal, n == 1,
               let data = FileManager.default.contents(atPath: dir + "/local-turn-id"),
               let id = String(data: data, encoding: .utf8) {
                // The relay now holds the reader's own send under the same durable turn ID as the local fallback.
                item = ThreadItem(guid: "m121", ts: base + 121_000, fromMe: true, text: "Synthetic own send probe",
                                  origin: "mairon", turn: ThreadTurnRef(id: id, state: "replied"))
            }
            let page = ThreadPage(items: [item], nextAfter: "v3:\(20 + n):0000000000000000", epoch: epoch)
            FileManager.default.createFile(atPath: dir + "/served-\(n)", contents: Data())
            return page
        }
    }
}
#endif

private extension View {
    @ViewBuilder func navigationBarTitleDisplayModeIfAvailable() -> some View {
        #if os(iOS)
        self.navigationBarTitleDisplayMode(.inline)
        #else
        self
        #endif
    }
}

/// Viewport bookkeeping for the Messages transcript. Not observed state: reading it never re-renders.
private final class ReaderAnchor {
    enum Navigation { case bottom }
    struct Pending { let guid: String; let minY: CGFloat; let height: CGFloat; let viewportHeight: CGFloat; let generation: Int }
    var frames: [String: CGRect] = [:]
    var viewportHeight: CGFloat = 0
    var tailY: CGFloat?
    var viewport = ConversationViewportPolicy()
    /// Ownership token for one restore. Anything that makes a restore wrong (a drag, a send, a lane or origin
    /// change, the view leaving, a newer capture) bumps it, so a restore already scheduled can no longer commit.
    private(set) var generation = 0
    private var pending: Pending?
    private(set) var navigation: Navigation?
    var pendingGuid: String? { pending?.guid }
    #if MAIRON_UI_TEST_FIXTURES
    var fixturePending: Pending? { pending }
    #endif

    /// Anchor on the topmost row that is fully inside the viewport and shorter than it, so the restore never
    /// has to place a clipped or taller-than-viewport row. If no row qualifies, there is no anchor and the
    /// transcript is left alone.
    func remember() {
        invalidate()
        let usable = frames.filter { $0.value.minY >= 0 && $0.value.maxY <= viewportHeight && $0.value.height < viewportHeight }
        guard let top = usable.min(by: { $0.value.minY < $1.value.minY }) else { pending = nil; return }
        pending = Pending(guid: top.key, minY: top.value.minY, height: top.value.height, viewportHeight: viewportHeight, generation: generation)
    }

    func invalidate() { generation += 1; pending = nil; navigation = nil }
    func recordNavigation(_ action: Navigation, whileLoadingEarlier: Bool) {
        invalidate()
        if whileLoadingEarlier { navigation = action }
    }
    func takeNavigation() -> Navigation? { defer { navigation = nil }; return navigation }
    func takePending() -> Pending? { defer { pending = nil }; return pending }
}

private struct ConversationTailFrameKey: PreferenceKey {
    static var defaultValue: CGFloat? { nil }
    static func reduce(value: inout CGFloat?, nextValue: () -> CGFloat?) { value = nextValue() ?? value }
}

private struct ReaderRowFramesKey: PreferenceKey {
    static var defaultValue: [String: CGRect] = [:]
    static func reduce(value: inout [String: CGRect], nextValue: () -> [String: CGRect]) {
        value.merge(nextValue()) { _, new in new }
    }
}

/// Separate from LaneThreads state: no relay client, transcript, draft, or selected lane.
private struct BrowserShortcutsSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @AppStorage("mairon.browser-shortcuts.v1") private var saved = Data()
    @State private var name = ""
    @State private var address = ""
    @State private var browserCouldNotOpen = false

    private var shortcuts: [WebChatShortcut] {
        (try? JSONDecoder().decode([WebChatShortcut].self, from: saved)) ?? []
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("Open web chat") {
                    Text("Opens the link outside Mairon with your device's default handler. If an app is associated with the site it may open instead of a browser. Mairon cannot tell whether the page loaded or you signed in, and never sends or syncs messages through shortcuts.")
                        .foregroundStyle(.secondary)
                    ForEach(shortcuts) { shortcut in
                        if let url = shortcut.url {
                            HStack {
                                Button {
                                    openURL(url) { accepted in browserCouldNotOpen = !accepted }
                                } label: {
                                    VStack(alignment: .leading) {
                                        Label(shortcut.name, systemImage: "arrow.up.right.square")
                                        Text(url.host ?? "").font(.caption).foregroundStyle(.secondary)
                                    }
                                }.buttonStyle(.borderless)
                                Spacer()
                                Button(role: .destructive) { save(shortcuts.filter { $0.id != shortcut.id }) } label: {
                                    Image(systemName: "trash")
                                }
                                .buttonStyle(.borderless)
                                .accessibilityLabel("Remove \(shortcut.name)")
                            }
                        }
                    }
                }
                Section("Add on this device") {
                    TextField("Name", text: $name)
                    TextField("HTTPS address", text: $address)
                        .autocorrectionDisabled()
                    Text("Use a browser chat link without credentials, query parameters, or a fragment.")
                        .font(.caption).foregroundStyle(.secondary)
                    Button("Add shortcut") {
                        guard let shortcut = WebChatShortcut(name: name, address: address),
                              !shortcuts.contains(where: { $0.url == shortcut.url }) else { return }
                        save(shortcuts + [shortcut])
                        name = ""
                        address = ""
                    }
                    .disabled(!canAdd)
                }
            }
            .navigationTitle("Browser shortcuts")
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .alert("Couldn't open this link", isPresented: $browserCouldNotOpen) {
                Button("OK", role: .cancel) {}
            }
        }
        #if os(macOS)
        .frame(minWidth: 420, minHeight: 330)
        #endif
    }

    private var canAdd: Bool {
        guard let shortcut = WebChatShortcut(name: name, address: address) else { return false }
        return !shortcuts.contains { $0.url == shortcut.url }
    }

    private func save(_ shortcuts: [WebChatShortcut]) {
        if let data = try? JSONEncoder().encode(shortcuts) { saved = data }
    }
}

/// The saved transcript never feeds the Messages cache or its outbox.
private struct SavedMaironConversation: View {
    struct Pending: Codable, Equatable { let id: UUID; let revision: String; let pairing: String }
    struct Target: Equatable { let id: UUID; let side: SavedHistorySide }
    var client: InstinctChatClient?
    let pairing: String
    let revision: String
    let fixtureSession: String?
    let active: Bool
    let connected: Bool
    let refreshToken: Int
    @Environment(\.scenePhase) private var scenePhase
    @FocusState private var writing: Bool
    @State private var history = SavedHistoryView()
    @State private var draft = ""
    @State private var reply: Target?
    @State private var confirm: UUID?
    @State private var pending: Pending?
    @State private var pendingDraft: String?
    @State private var busy = false
    @State private var reading = false
    @State private var blocked = false
    @State private var requestGeneration = 0
    @State private var notice = ""

    private static let staleCopy = "Couldn't refresh. Showing the last saved copy."
    private var queueURL: URL {
        URL.applicationSupportDirectory.appending(path: "mairon-app-history-receipt.json")
    }
    private var excerpt: String? {
        guard let reply, let parent = entries.first(where: { $0.id == reply.id && $0.state == .accepted }) else { return nil }
        return reply.side == .message ? parent.text : parent.answer
    }
    private var entries: [SavedHistoryEntry] { history.entries }
    private var ready: Bool { history.ready }
    private var refreshKey: String { "\(active)|\(connected)|\(scenePhase == .active)|\(refreshToken)" }

    var body: some View {
        if active {
            VStack(alignment: .leading, spacing: 8) {
                Text("Saved on the paired Mac. Removing here leaves Messages unchanged. Unsending in Messages leaves this copy here.")
                    .font(.footnote).foregroundStyle(.secondary)
                HStack {
                    Button("Refresh Mairon history") { Task { await refresh(); await reconcile() } }
                    if reading { ProgressView().controlSize(.small) }
                }.disabled(busy)
                if history.needsConnection { Text("Needs a connection to show saved Mairon history.").font(.callout) }
                if history.showingStaleCopy { Text(Self.staleCopy).font(.callout) }
                if !notice.isEmpty { Text(notice).font(.callout) }
                if pending != nil {
                    HStack {
                        Text("Receipt unconfirmed. No automatic resend.").font(.footnote)
                        Button("Check receipt") { Task { await reconcile() } }.disabled(busy)
                    }
                }
                if ready && entries.isEmpty { Text("No saved Mairon messages yet.").foregroundStyle(.secondary) }
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 9) {
                        ForEach(SavedHistoryAssembly.rows(entries)) { row in
                            VStack(alignment: .leading, spacing: 5) {
                                if row.unavailableParent { Text("Parent unavailable").font(.caption) }
                                else if let side = row.entry.parentKind { Text(side == .answer ? "Reply to answer" : "Reply to your message").font(.caption) }
                                if row.entry.state == .removed { Text("Message removed").foregroundStyle(.secondary) }
                                else if let text = row.entry.text {
                                    Text("You").font(.caption.weight(.semibold))
                                    Text(text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                                    HStack {
                                        Button("Reply") { select(row.id, side: .message) }
                                            .accessibilityLabel("Reply to your message: \(String(text.prefix(80)))")
                                        Button("Remove") { confirm = row.id }
                                            .accessibilityLabel("Remove message: \(String(text.prefix(80)))")
                                    }
                                    if let answer = row.entry.answer {
                                        Text("Instinct").font(.caption.weight(.semibold))
                                        Text(answer).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                                        Button("Reply to answer") { select(row.id, side: .answer) }
                                            .accessibilityLabel("Reply to answer: \(String(answer.prefix(80)))")
                                    }
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading).padding(8)
                            .background(.quaternary, in: RoundedRectangle(cornerRadius: 9))
                            .padding(.leading, CGFloat(row.depth) * 12)
                            .accessibilityIdentifier("saved-history-turn-\(row.id.uuidString.lowercased())")
                        }
                    }
                }
                if let excerpt {
                    VStack(alignment: .leading) {
                        Text(reply?.side == .answer ? "Reply to answer" : "Reply to your message").font(.caption)
                        Text(excerpt).lineLimit(3)
                        Button("Clear reply target") { reply = nil }
                    }.accessibilityIdentifier("saved-history-target")
                }
                if blocked {
                    Text("The reply target is gone. Your draft is still here.").font(.callout)
                    Button("Write as a new message") { blocked = false; writing = true }
                }
                TextField("Write in Mairon", text: $draft, axis: .vertical).lineLimit(2...4).focused($writing)
                    .accessibilityIdentifier("saved-history-editor")
                Button("Send in Mairon") { Task { await send() } }
                    .disabled(!ready || busy || pending != nil || blocked || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || (reply != nil && excerpt == nil))
            }
            .padding(.horizontal, 16).padding(.vertical, 8)
            .task(id: refreshKey) {
                if !connected || scenePhase != .active { clearHistory(); return }
                pending = loadPending()
                await refresh(); await reconcile()
            }
            .onDisappear { clearHistory() }
            .confirmationDialog("Remove from Mairon?", isPresented: Binding(get: { confirm != nil }, set: { if !$0 { confirm = nil } })) {
                if let confirm { Button("Remove from Mairon", role: .destructive) { Task { await remove(confirm) } } }
                Button("Cancel", role: .cancel) { confirm = nil }
            } message: { Text("The message and any answer will be removed for paired Mairon clients. The Messages copy stays unchanged.") }
        }
    }

    private func select(_ id: UUID, side: SavedHistorySide) { reply = Target(id: id, side: side); blocked = false; writing = true }
    private func clearHistory() { requestGeneration &+= 1; history.clear(); confirm = nil; reading = false }
    private func current(_ generation: Int) -> Bool {
        requestGeneration == generation && (fixtureSession != nil || client?.currentReplyPairing == pairing) && !Task.isCancelled
    }
    private func loadPending() -> Pending? {
        guard fixtureSession == nil else { return nil }
        guard let data = try? Data(contentsOf: queueURL),
              let saved = try? JSONDecoder().decode(Pending.self, from: data) else { return nil }
        guard saved.revision == revision, saved.pairing == pairing else { return nil }
        return saved
    }
    private func storePending(_ record: Pending) throws {
        try FileManager.default.createDirectory(at: queueURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(record).write(to: queueURL, options: .atomic)
        pending = record
    }
    private func forget(_ record: Pending) {
        if loadPending() == record { try? FileManager.default.removeItem(at: queueURL) }
        if pending == record { pending = nil }
    }
    /// Every call reads; the newest complete snapshot wins. A read that started earlier, failed or
    /// stopped partway leaves what is on screen, so it can neither erase nor bring back a row.
    private func refresh() async {
        guard active, connected, !busy else { return }
        #if MAIRON_UI_TEST_FIXTURES
        if let fixtureSession {
            let parent = UUID(uuidString: "a0000000-0000-4000-8000-000000000001")!
            let child = UUID(uuidString: "a0000000-0000-4000-8000-000000000002")!
            let removed = UserDefaults.standard.bool(forKey: "mairon.ui.saved-removed." + fixtureSession)
            let read = history.begin()
            history.accept([SavedHistoryEntry(id: parent, acceptedAt: 1, state: removed ? .removed : .accepted,
                                              text: "Saved synthetic parent", answer: "Saved synthetic answer"),
                            SavedHistoryEntry(id: child, acceptedAt: 2, parentID: parent, parentKind: .answer,
                                              text: "Saved synthetic nested child")], read: read)
            return
        }
        #endif
        guard let client, client.currentReplyPairing == pairing else { return }
        let generation = requestGeneration, read = history.begin()
        reading = true
        defer { if requestGeneration == generation && history.isLatest(read) { reading = false } }
        for attempt in 0...1 {
            do {
                var assembly = SavedHistoryAssembly(revision: revision), cursor: String?
                repeat {
                    let page = try await client.savedHistory(revision: revision, pairing: pairing, cursor: cursor)
                    guard current(generation) else { return }
                    cursor = try assembly.add(page)
                } while cursor != nil
                guard current(generation), history.accept(assembly.complete, read: read) else { return }
                if reply != nil && excerpt == nil { reply = nil; blocked = true }
                return
            } catch {
                guard current(generation) else { return }
                if attempt == 0, case InstinctClientError.server(409) = error { continue }
                history.fail(read: read)
                return
            }
        }
    }
    private func reconcile() async {
        guard let client, let record = pending, !busy else { return }
        let generation = requestGeneration
        guard let receipt = try? await client.savedMutation(id: record.id, revision: revision, pairing: pairing, remove: false),
              current(generation), ["pending", "replied", "removed"].contains(receipt.state) else { return }
        forget(record)
        if let sent = pendingDraft, sent == draft { draft = ""; reply = nil }
        pendingDraft = nil
        notice = receipt.state == "removed" ? "That message was removed." : "The relay confirmed receipt."
        await refresh()
    }
    private func send() async {
        guard let client, !busy, ready, !blocked, pending == nil, reply == nil || excerpt != nil,
              !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, draft.unicodeScalars.count <= 12_000 else { return }
        let record = Pending(id: UUID(), revision: revision, pairing: pairing), selected = reply, text = draft
        do { try storePending(record) }
        catch { notice = "Could not save a receipt ID. Nothing was sent."; return }
        pendingDraft = text; busy = true; requestGeneration &+= 1; reading = false
        let generation = requestGeneration
        do {
            let receipt = try await client.savedSend(id: record.id, revision: revision, pairing: pairing, text: text,
                                                     parent: selected?.id, side: selected?.side)
            if current(generation), ["pending", "replied"].contains(receipt.state) {
                forget(record); if draft == text { draft = ""; reply = nil }; pendingDraft = nil
            }
        } catch InstinctClientError.notSent {
            if current(generation) {
                forget(record); pendingDraft = nil
                if selected != nil { reply = nil; blocked = true }
                notice = "Not sent. Review the conversation before trying again."
            }
        } catch { if current(generation) { notice = "Receipt uncertain. This message will not be resent." } }
        busy = false; await refresh()
    }
    private func remove(_ id: UUID) async {
        guard !busy, ready else { return }
        #if MAIRON_UI_TEST_FIXTURES
        if let fixtureSession {
            guard id.uuidString.lowercased() == "a0000000-0000-4000-8000-000000000001" else { return }
            confirm = nil
            if reply?.id == id { reply = nil; blocked = true }
            UserDefaults.standard.set(true, forKey: "mairon.ui.saved-removed." + fixtureSession)
            await refresh(); return
        }
        #endif
        guard let client else { return }
        busy = true; clearHistory()
        let generation = requestGeneration
        if reply?.id == id { reply = nil; blocked = true }
        do {
            let receipt = try await client.savedMutation(id: id, revision: revision, pairing: pairing, remove: true)
            if current(generation), receipt.state == "removed" { notice = "Removed from Mairon." }
        } catch { if current(generation) { notice = "Removal not confirmed. Checking the current conversation." } }
        busy = false; await refresh()
    }
}
