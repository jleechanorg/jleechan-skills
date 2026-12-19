import AVKit
import Foundation
import MaironCore
import QuickLook
import SwiftUI

#if os(iOS)
import UIKit
#elseif os(macOS)
import AppKit
#endif

/// Loads private media for one lane and turn. Temporary files are unique to
/// this view instance and are removed when the thread leaves the screen.
struct ThreadMedia: View {
    let lane: String
    var turnID: UUID? = nil
    /// A whole-conversation message GUID; when set, bytes come from the thread media request.
    var itemGUID: String? = nil
    let attachments: [ChatMedia]

    @State private var states: [String: LoadState] = [:]
    @State private var players: [String: AVPlayer] = [:]
    @State private var retryTasks: [String: Task<Void, Never>] = [:]
    @State private var previewURL: URL?

    private var requestIdentity: String {
        "\(lane):\(itemGUID ?? turnID?.uuidString ?? ""):" + attachments.map(\.id).joined(separator: ",")
    }

    private var comparison: (before: ChatMedia, after: ChatMedia)? {
        guard let before = attachments.first(where: { $0.kind == "image" && $0.label == "before" }),
              let after = attachments.first(where: { $0.kind == "image" && $0.label == "after" })
        else { return nil }
        return (before, after)
    }

    private var remainingAttachments: [ChatMedia] {
        guard let comparison else { return attachments }
        return attachments.filter { $0.id != comparison.before.id && $0.id != comparison.after.id }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let comparison {
                HStack(alignment: .top, spacing: 10) {
                    attachmentTile(comparison.before)
                        .frame(maxWidth: .infinity)
                    attachmentTile(comparison.after)
                        .frame(maxWidth: .infinity)
                }
            }
            ForEach(remainingAttachments) { attachment in
                attachmentTile(attachment)
            }
        }
        .task(id: requestIdentity) { await loadAttachments() }
        .quickLookPreview($previewURL)
        .onDisappear { removeTemporaryMedia() }
    }

    @ViewBuilder
    private func attachmentTile(_ attachment: ChatMedia) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            if attachment.kind != "file" {
                Text(attachment.label?.capitalized ?? attachment.kind.capitalized)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
            } else if case .file = states[attachment.id] {
                EmptyView()
            } else {
                Label { Text(verbatim: attachment.displayFilename) } icon: { Image(systemName: "doc") }
                    .font(.caption.weight(.semibold))
            }
            switch states[attachment.id] {
            case .loading, nil:
                ProgressView()
                    .frame(maxWidth: .infinity, minHeight: 100)
                    .accessibilityLabel("Loading \(attachment.label ?? attachment.kind)")
            case .failed:
                VStack(spacing: 8) {
                    Label("Media could not be loaded", systemImage: "exclamationmark.triangle")
                        .font(.caption)
                    Button("Retry") { retry(attachment) }
                        .buttonStyle(.bordered)
                }
                .frame(maxWidth: .infinity, minHeight: 100)
            case .file(let url, let size, let preview):
                Button { previewURL = url } label: {
                    Label {
                        HStack(spacing: 8) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(verbatim: attachment.displayFilename).lineLimit(2)
                                Text(ByteCountFormatter.string(fromByteCount: Int64(size), countStyle: .file))
                                    .font(.caption).foregroundStyle(Color.primary)
                            }
                            Spacer(minLength: 5)
                            Image(systemName: "arrow.up.right.square").accessibilityHidden(true)
                        }
                    } icon: { Image(systemName: "doc") }
                    .frame(minHeight: 36)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.bordered)
                .accessibilityHint("Opens a preview of this attachment")
                .accessibilityIdentifier("thread-file-\(attachment.id)")
                if let preview {
                    Text(verbatim: preview).font(.callout.monospaced()).lineLimit(8).textSelection(.enabled)
                }
            case .loaded(let url):
                if attachment.kind == "video", let player = players[attachment.id] {
                    VideoPlayer(player: player)
                        .accessibilityLabel("Received video")
                        .accessibilityIdentifier("thread-video-\(attachment.id)")
                        .frame(maxWidth: .infinity)
                        .frame(height: 260)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                } else if attachment.kind == "image", let image = image(at: url) {
                    image
                        .resizable()
                        .scaledToFit()
                        .accessibilityLabel("Received image attachment")
                        .accessibilityIdentifier("thread-image-\(attachment.id)")
                        .frame(maxWidth: .infinity)
                        .frame(maxHeight: 300)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                } else {
                    VStack(spacing: 8) {
                        Label("Media could not be displayed", systemImage: "exclamationmark.triangle")
                            .font(.caption)
                        Button("Retry") { retry(attachment) }
                            .buttonStyle(.bordered)
                    }
                    .frame(maxWidth: .infinity, minHeight: 100)
                }
            }
        }
    }

    // The UI test fixture is compiled out of distributable builds.
    private var fixtureBytes: [String: Data]? {
        #if MAIRON_UI_TEST_FIXTURES
        guard itemGUID == "fx-received-files",
              ProcessInfo.processInfo.environment["MAIRON_UI_FIXTURE_THREAD"] == "received-files" else { return nil }
        return [
            "fx-md": Data("Synthetic Markdown attachment".utf8),
            "fx-txt": Data("Synthetic text attachment".utf8),
            "fx-zip": Data(base64Encoded: "UEsDBBQAAAAAAPBukV3gcjvkGAAAABgAAAALAAAAZml4dHVyZS50eHRTeW50aGV0aWMgYXJjaGl2ZSBzYW1wbGVQSwECFAMUAAAAAADwbpFd4HI75BgAAAAYAAAACwAAAAAAAAAAAAAAgAEAAAAAZml4dHVyZS50eHRQSwUGAAAAAAEAAQA5AAAAQQAAAAAA") ?? Data(),
        ]
        #else
        return nil
        #endif
    }

    @MainActor
    private func loadAttachments() async {
        removeTemporaryMedia()
        guard !attachments.isEmpty else { return }
        states = [:]
        for attachment in attachments { states[attachment.id] = .loading }
        let client = fixtureBytes == nil ? InstinctChatClient.paired() : nil
        guard client != nil || fixtureBytes != nil else {
            markFailed(attachments)
            return
        }
        let expectedIdentity = requestIdentity
        for attachment in attachments {
            guard !Task.isCancelled, expectedIdentity == requestIdentity else { return }
            await load(attachment, client: client, expectedIdentity: expectedIdentity)
        }
    }

    @MainActor
    private func retry(_ attachment: ChatMedia) {
        removeTemporaryMedia(for: attachment.id)
        states[attachment.id] = .loading
        let client = fixtureBytes == nil ? InstinctChatClient.paired() : nil
        guard client != nil || fixtureBytes != nil else {
            states[attachment.id] = .failed
            return
        }
        let expectedIdentity = requestIdentity
        retryTasks[attachment.id]?.cancel()
        retryTasks[attachment.id] = Task {
            await load(attachment, client: client, expectedIdentity: expectedIdentity)
            retryTasks[attachment.id] = nil
        }
    }

    @MainActor
    private func load(_ attachment: ChatMedia, client: InstinctChatClient?, expectedIdentity: String) async {
        var temporaryDirectory: URL?
        do {
            guard ["image", "video", "file"].contains(attachment.kind) else {
                throw MediaError.unsupportedType
            }
            let data: Data
            if let fixtureBytes {
                guard let fixture = fixtureBytes[attachment.id] else { throw MediaError.empty }
                data = fixture
            } else if let client, let itemGUID {
                data = try await client.threadMedia(
                    guid: itemGUID,
                    attachment: ThreadItemAttachment(id: attachment.id, kind: attachment.kind)
                )
            } else if let client, let turnID {
                data = try await client.media(lane: lane, id: turnID, attachment: attachment)
            } else {
                throw MediaError.unsupportedType
            }
            guard !Task.isCancelled, expectedIdentity == requestIdentity else { return }
            guard !data.isEmpty else { throw MediaError.empty }

            let directory = FileManager.default.temporaryDirectory
                .appending(path: "mairon-thread-\(UUID().uuidString)", directoryHint: .isDirectory)
            temporaryDirectory = directory
            try FileManager.default.createDirectory(
                at: directory,
                withIntermediateDirectories: false,
                attributes: [.posixPermissions: 0o700]
            )
            let leaf = switch attachment.kind {
            case "video": "attachment.mp4"
            case "file": attachment.previewFilename
            default: "attachment.img"
            }
            let url = directory.appending(component: leaf)
            try data.write(to: url, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)

            if attachment.kind == "file" {
                // Private bytes are staged, never opened until the user taps.
                let preview = String(data: data.prefix(4096), encoding: .utf8)
                states[attachment.id] = .file(url, data.count, preview?.contains("\0") == false ? preview : nil)
                temporaryDirectory = nil
                return
            }
            if attachment.kind == "image" {
                guard image(at: url) != nil else {
                    try? FileManager.default.removeItem(at: directory)
                    throw MediaError.invalidImage
                }
            } else if attachment.kind == "video" {
                let asset = AVURLAsset(url: url)
                guard try await asset.load(.isPlayable) else {
                    throw MediaError.invalidVideo
                }
                guard !Task.isCancelled, expectedIdentity == requestIdentity else {
                    try? FileManager.default.removeItem(at: directory)
                    temporaryDirectory = nil
                    return
                }
                players[attachment.id] = AVPlayer(url: url)
            } else {
                try? FileManager.default.removeItem(at: directory)
                temporaryDirectory = nil
                throw MediaError.unsupportedType
            }
            guard !Task.isCancelled, expectedIdentity == requestIdentity else {
                players[attachment.id]?.pause()
                players[attachment.id] = nil
                try? FileManager.default.removeItem(at: directory)
                temporaryDirectory = nil
                return
            }
            states[attachment.id] = .loaded(url)
            temporaryDirectory = nil
        } catch {
            if let temporaryDirectory {
                try? FileManager.default.removeItem(at: temporaryDirectory)
            }
            guard !Task.isCancelled, expectedIdentity == requestIdentity else { return }
            states[attachment.id] = .failed
        }
    }

    @MainActor
    private func markFailed(_ items: [ChatMedia]) {
        for item in items { states[item.id] = .failed }
    }

    @MainActor
    private func removeTemporaryMedia(for onlyID: String? = nil) {
        let ids = onlyID.map { [$0] } ?? Array(Set(states.keys).union(players.keys).union(retryTasks.keys))
        for id in ids {
            retryTasks[id]?.cancel()
            retryTasks[id] = nil
            players[id]?.pause()
            players[id] = nil
            switch states[id] {
            case .loaded(let url), .file(let url, _, _):
                if previewURL == url { previewURL = nil }
                try? FileManager.default.removeItem(at: url.deletingLastPathComponent())
            default: break
            }
            states[id] = nil
        }
    }

    private func image(at url: URL) -> Image? {
        #if os(iOS)
        guard let image = UIImage(contentsOfFile: url.path) else { return nil }
        return Image(uiImage: image)
        #elseif os(macOS)
        guard let image = NSImage(contentsOf: url) else { return nil }
        return Image(nsImage: image)
        #else
        return nil
        #endif
    }
}

private enum LoadState {
    case loading
    case loaded(URL)
    case file(URL, Int, String?)
    case failed
}

private enum MediaError: Error {
    case empty
    case invalidImage
    case invalidVideo
    case unsupportedType
}
