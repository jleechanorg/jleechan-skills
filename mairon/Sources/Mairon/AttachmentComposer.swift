import CryptoKit
import Foundation
import MaironCore
import SwiftUI
import UniformTypeIdentifiers

#if os(iOS)
import PhotosUI
import UIKit
#elseif os(macOS)
import AppKit
#endif

struct AttachmentScope: Hashable, Sendable {
    let origin: String
    let laneID: String
}

struct ThreadAttachment: Codable, Identifiable, Equatable, Sendable {
    let id: UUID
    let name: String
    let kind: String
    let contentType: String?

    init(id: UUID = UUID(), name: String, kind: String, contentType: String? = nil) {
        self.id = id
        self.name = name
        self.kind = kind
        self.contentType = contentType
    }
}

enum ThreadAttachmentStore {
    static let maximumBytes = 32 * 1024 * 1024

    static func metadataKey(scope: AttachmentScope, purpose: String) -> String {
        "mairon.threadAttachment.\(digest(scope.origin + "\u{0}" + scope.laneID)).\(digest(purpose))"
    }

    static func write(_ data: Data, attachment: ThreadAttachment, scope: AttachmentScope) throws {
        guard data.count <= maximumBytes else { throw AttachmentImportError.tooLarge }
        let directory = try directory(for: scope)
        let file = directory.appending(path: attachment.id.uuidString.lowercased())
        try data.write(to: file, options: .atomic)
        #if os(iOS)
        try FileManager.default.setAttributes([.protectionKey: FileProtectionType.complete],
                                              ofItemAtPath: file.path)
        #elseif os(macOS)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
        #endif
        excludeFromBackup(file)
    }

    static func prepare(data: Data, name: String, kind: String, contentType: String?,
                        scope: AttachmentScope) throws -> ThreadAttachment {
        guard !data.isEmpty else { throw AttachmentImportError.invalidFile }
        guard data.count <= maximumBytes else { throw AttachmentImportError.tooLarge }
        guard name == name.trimmingCharacters(in: .whitespacesAndNewlines),
              !name.isEmpty, name != ".", name != "..", name.utf8.count <= 255,
              !name.contains("/"), !name.contains("\\"),
              !name.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
              ["image", "video", "file"].contains(kind) else {
            throw AttachmentImportError.unsupportedFile
        }
        let attachment = ThreadAttachment(name: name, kind: kind, contentType: contentType)
        try write(data, attachment: attachment, scope: scope)
        return attachment
    }

    static func fileURL(for attachment: ThreadAttachment, scope: AttachmentScope) throws -> URL {
        try directory(for: scope).appending(path: attachment.id.uuidString.lowercased())
    }

    static func read(_ attachment: ThreadAttachment, scope: AttachmentScope) throws -> Data {
        let file = try fileURL(for: attachment, scope: scope)
        let values = try file.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey])
        guard values.isRegularFile == true,
              let size = values.fileSize, size >= 0, size <= maximumBytes else {
            throw AttachmentImportError.invalidFile
        }
        return try Data(contentsOf: file, options: [.mappedIfSafe])
    }

    static func contains(_ attachment: ThreadAttachment, scope: AttachmentScope) -> Bool {
        guard let file = try? fileURL(for: attachment, scope: scope),
              let values = try? file.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey]) else { return false }
        return values.isRegularFile == true && (values.fileSize ?? maximumBytes + 1) <= maximumBytes
    }

    static func upload(_ attachment: ThreadAttachment, scope: AttachmentScope) throws -> ChatUpload {
        ChatUpload(name: attachment.name, kind: attachment.kind, data: try read(attachment, scope: scope))
    }

    static func remove(_ attachment: ThreadAttachment, scope: AttachmentScope) {
        guard let file = try? fileURL(for: attachment, scope: scope) else { return }
        try? FileManager.default.removeItem(at: file)
    }

    private static func directory(for scope: AttachmentScope) throws -> URL {
        let base = try FileManager.default.url(for: .applicationSupportDirectory,
                                               in: .userDomainMask,
                                               appropriateFor: nil,
                                               create: true)
            .appending(path: "Mairon/ThreadAttachments", directoryHint: .isDirectory)
        let originDirectory = base.appending(path: digest(scope.origin), directoryHint: .isDirectory)
        let laneDirectory = originDirectory.appending(path: digest(scope.laneID), directoryHint: .isDirectory)
        #if os(iOS)
        try FileManager.default.createDirectory(at: laneDirectory, withIntermediateDirectories: true,
                                                attributes: [.protectionKey: FileProtectionType.complete])
        #else
        try FileManager.default.createDirectory(at: laneDirectory, withIntermediateDirectories: true)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: base.path)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: originDirectory.path)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: laneDirectory.path)
        #endif
        excludeFromBackup(base)
        excludeFromBackup(originDirectory)
        excludeFromBackup(laneDirectory)
        return laneDirectory
    }

    private static func digest(_ value: String) -> String {
        SHA256.hash(data: Data(value.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private static func excludeFromBackup(_ url: URL) {
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var mutable = url
        try? mutable.setResourceValues(values)
    }
}

private enum AttachmentImportError: LocalizedError {
    case tooLarge
    case invalidFile
    case unsupportedFile

    var errorDescription: String? {
        switch self {
        case .tooLarge: "Files must be 32 MB or smaller."
        case .invalidFile: "This file could not be read. Choose it again."
        case .unsupportedFile: "This file type is not supported."
        }
    }
}

struct AttachmentThumbnail: View {
    let attachment: ThreadAttachment
    let scope: AttachmentScope
    @State private var data: Data?

    var body: some View {
        Group {
            if attachment.kind == "image", let image {
                image.resizable().scaledToFill()
            } else {
                Image(systemName: icon).foregroundStyle(.secondary)
            }
        }
        .frame(width: 32, height: 32)
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .task(id: "\(scope.origin)|\(scope.laneID)|\(attachment.id)") {
            data = nil
            data = try? ThreadAttachmentStore.read(attachment, scope: scope)
        }
    }

    static func renderedImage(from data: Data) -> Image? {
        #if os(iOS)
        guard let thumbnail = UIImage(data: data) else { return nil }
        return Image(uiImage: thumbnail)
        #elseif os(macOS)
        guard let thumbnail = NSImage(data: data) else { return nil }
        return Image(nsImage: thumbnail)
        #else
        return nil
        #endif
    }

    static func symbol(for kind: String) -> String {
        switch kind {
        case "image": "photo"
        case "video": "video"
        default: "doc"
        }
    }

    private var image: Image? { data.flatMap(Self.renderedImage(from:)) }
    private var icon: String { Self.symbol(for: attachment.kind) }
}

/// Import and preview one attachment for a specific lane. The scope is captured
/// when the picker opens and accompanies the result even if the user switches lanes.
struct AttachmentComposer: View {
    let scope: AttachmentScope
    let laneName: String
    let supported: Bool
    let attachments: [ThreadAttachment]
    let onAdd: (AttachmentScope, ThreadAttachment) -> Void
    let onRemove: (AttachmentScope, ThreadAttachment) -> Void

    @State private var importingScopes = Set<AttachmentScope>()
    @State private var importErrors: [AttachmentScope: String] = [:]
    @State private var fileImporterPresented = false
    @State private var importScope: AttachmentScope?
    #if os(iOS)
    @State private var photoPickerPresented = false
    @State private var pickingVideo = false
    @State private var photoItem: PhotosPickerItem?
    #endif

    static func unsupportedNotice(for laneName: String) -> String {
        "Attachments aren’t available for \(laneName)."
    }

    static func mediaKind(for contentType: UTType) -> String {
        contentType.conforms(to: .image) ? "image"
            : (contentType.conforms(to: .movie) || contentType.conforms(to: .video)) ? "video" : "file"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if supported {
                HStack(spacing: 10) {
                    Menu {
                        #if os(iOS)
                        Button { beginPhotoImport(video: false) } label: {
                            Label("Photo", systemImage: "photo")
                        }
                        Button { beginPhotoImport(video: true) } label: {
                            Label("Video", systemImage: "video")
                        }
                        #endif
                        Button { beginFileImport() } label: {
                            Label("File", systemImage: "doc")
                        }
                    } label: {
                        Image(systemName: "plus.circle")
                            .font(.title2)
                            .accessibilityLabel("Add photo, video, or file")
                    }
                    .disabled(importingScopes.contains(scope) || !attachments.isEmpty)
                    .accessibilityIdentifier("attachment-add")

                    ForEach(attachments) { attachment in
                        attachmentPreview(attachment)
                    }
                    if importingScopes.contains(scope) {
                        ProgressView("Adding attachment…")
                            .font(.caption)
                            .accessibilityIdentifier("attachment-import-progress")
                    }
                }
                if let importError = importErrors[scope] {
                    Text(importError).font(.caption).foregroundStyle(.red)
                        .accessibilityIdentifier("attachment-import-error")
                }
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    Label(Self.unsupportedNotice(for: laneName), systemImage: "paperclip")
                        .font(.caption).foregroundStyle(.secondary)
                        .accessibilityIdentifier("attachment-unsupported")
                    ForEach(attachments) { attachment in
                        attachmentPreview(attachment)
                    }
                }
            }
        }
        .fileImporter(isPresented: $fileImporterPresented,
                      allowedContentTypes: [.item],
                      allowsMultipleSelection: false,
                      onCompletion: importFileResult)
        #if os(iOS)
        .photosPicker(isPresented: $photoPickerPresented,
                      selection: $photoItem,
                      matching: pickingVideo ? .videos : .images,
                      photoLibrary: .shared())
        .onChange(of: photoItem) { _, item in
            guard let item, let capturedScope = importScope else { return }
            Task { await importPhoto(item, scope: capturedScope) }
        }
        #endif
    }

    @ViewBuilder private func attachmentPreview(_ attachment: ThreadAttachment) -> some View {
        HStack(spacing: 7) {
            AttachmentThumbnail(attachment: attachment, scope: scope)
            Text(attachment.name)
                .font(.caption).lineLimit(1).truncationMode(.middle)
                .frame(maxWidth: 150)
            Button {
                ThreadAttachmentStore.remove(attachment, scope: scope)
                onRemove(scope, attachment)
            } label: {
                Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Remove \(attachment.name)")
            .accessibilityIdentifier("attachment-remove-\(attachment.id.uuidString)")
        }
        .padding(.horizontal, 10).padding(.vertical, 7)
        .background(.quaternary, in: Capsule())
        .accessibilityElement(children: .contain)
    }

    private func beginFileImport() {
        importScope = scope
        importErrors[scope] = nil
        fileImporterPresented = true
    }

    #if os(iOS)
    private func beginPhotoImport(video: Bool) {
        importScope = scope
        importErrors[scope] = nil
        photoItem = nil
        pickingVideo = video
        photoPickerPresented = true
    }

    @MainActor private func importPhoto(_ item: PhotosPickerItem, scope capturedScope: AttachmentScope) async {
        importingScopes.insert(capturedScope)
        defer {
            importingScopes.remove(capturedScope)
            if importScope == capturedScope { photoItem = nil }
        }
        do {
            guard let data = try await item.loadTransferable(type: Data.self) else {
                throw AttachmentImportError.invalidFile
            }
            let contentType = item.supportedContentTypes.first
            let kind = contentType.map(Self.mediaKind(for:)) ?? "image"
            let ext = contentType?.preferredFilenameExtension
            let name = kind == "video" ? "Video\(ext.map { ".\($0)" } ?? "")"
                : "Photo\(ext.map { ".\($0)" } ?? "")"
            try add(data: data, name: name, kind: kind,
                    contentType: contentType?.identifier, scope: capturedScope)
        } catch {
            importErrors[capturedScope] = error.localizedDescription
        }
    }
    #endif

    private func importFileResult(_ result: Result<[URL], Error>) {
        let capturedScope = importScope ?? scope
        switch result {
        case .failure(let error):
            guard !(error is CancellationError) else { return }
            importErrors[capturedScope] = error.localizedDescription
        case .success(let urls):
            guard let url = urls.first else { return }
            Task { await importFile(url, scope: capturedScope) }
        }
    }

    @MainActor private func importFile(_ url: URL, scope capturedScope: AttachmentScope) async {
        importingScopes.insert(capturedScope)
        defer { importingScopes.remove(capturedScope) }
        let didAccess = url.startAccessingSecurityScopedResource()
        defer { if didAccess { url.stopAccessingSecurityScopedResource() } }
        do {
            let values = try url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey, .contentTypeKey])
            guard values.isRegularFile == true, let size = values.fileSize, size >= 0 else {
                throw AttachmentImportError.invalidFile
            }
            guard size <= ThreadAttachmentStore.maximumBytes else { throw AttachmentImportError.tooLarge }
            guard let contentType = values.contentType else { throw AttachmentImportError.unsupportedFile }
            let kind = Self.mediaKind(for: contentType)
            let data = try Data(contentsOf: url, options: [.mappedIfSafe])
            try add(data: data, name: safeFilename(url.lastPathComponent), kind: kind,
                    contentType: contentType.identifier, scope: capturedScope)
        } catch {
            importErrors[capturedScope] = error.localizedDescription
        }
    }

    @MainActor private func add(data: Data, name: String, kind: String,
                                contentType: String?, scope capturedScope: AttachmentScope) throws {
        guard !data.isEmpty else { throw AttachmentImportError.invalidFile }
        let attachment = try ThreadAttachmentStore.prepare(data: data, name: name, kind: kind,
                                                           contentType: contentType, scope: capturedScope)
        importErrors[capturedScope] = nil
        onAdd(capturedScope, attachment)
    }

    private func safeFilename(_ name: String) -> String {
        let value = String(URL(fileURLWithPath: name).lastPathComponent
            .replacingOccurrences(of: "\\", with: "_")
            .replacingOccurrences(of: "/", with: "_").unicodeScalars
            .filter { !CharacterSet.controlCharacters.contains($0) })
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty, value != ".", value != ".." else { return "Attachment" }
        var result = ""
        for character in value {
            guard (result + String(character)).utf8.count <= 240 else { break }
            result.append(character)
        }
        return result.isEmpty ? "Attachment" : result
    }
}
