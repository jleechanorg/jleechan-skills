import CryptoKit
import Foundation
import MaironCore
import SwiftUI
import UniformTypeIdentifiers

import AVFoundation
#if os(iOS)
import PhotosUI
import UIKit
#elseif os(macOS)
import AppKit
import PhotosUI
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
    let byteCount: Int?

    init(id: UUID = UUID(), name: String, kind: String, contentType: String? = nil,
         byteCount: Int? = nil) {
        self.id = id
        self.name = name
        self.kind = kind
        self.contentType = contentType
        self.byteCount = byteCount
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
        do {
            try data.write(to: file, options: .atomic)
            #if os(iOS)
            try FileManager.default.setAttributes([.protectionKey: FileProtectionType.complete],
                                                  ofItemAtPath: file.path)
            #elseif os(macOS)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
            #endif
            excludeFromBackup(file)
        } catch {
            try? FileManager.default.removeItem(at: file)
            throw error
        }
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
        let attachment = ThreadAttachment(name: name, kind: kind, contentType: contentType,
                                          byteCount: data.count)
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

    static func uploads(_ attachments: [ThreadAttachment], scope: AttachmentScope) throws -> [ChatUpload] {
        // Owner request: up to 20 attachments; this is the per-message staging ceiling.
        guard !attachments.isEmpty, attachments.count <= 20 else { throw AttachmentImportError.invalidFile }
        var total = 0
        for attachment in attachments {
            guard let size = byteCount(attachment, scope: scope), size > 0 else {
                throw AttachmentImportError.invalidFile
            }
            guard size <= maximumBytes - total else { throw AttachmentImportError.tooLarge }
            total += size
        }
        return try attachments.map { try upload($0, scope: scope) }
    }

    static func byteCount(_ attachment: ThreadAttachment, scope: AttachmentScope) -> Int? {
        if let byteCount = attachment.byteCount { return byteCount }
        guard let file = try? fileURL(for: attachment, scope: scope),
              let size = try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize else { return nil }
        return size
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

/// Select and preview lane-scoped attachments. One import is committed atomically
/// in picker order, even if the user changes lanes while the picker is active.
struct AttachmentComposer: View {
    private struct ImportSnapshot: Sendable {
        let scope: AttachmentScope
        let existing: [ThreadAttachment]
        let maximumItems: Int
        let allowedKinds: [String]?
    }

    let scope: AttachmentScope
    let laneName: String
    let supported: Bool
    let attachments: [ThreadAttachment]
    let onAdd: (AttachmentScope, [ThreadAttachment]) -> Void
    let onRemove: (AttachmentScope, ThreadAttachment) -> Void
    let onImporting: (AttachmentScope, Bool) -> Void
    let maximumItems: Int
    let allowedKinds: [String]?
    let messageControls: LaneMessageControls?
    let batchLimit: String?
    let composerBackground: Color

    @State private var importingScopes = Set<AttachmentScope>()
    @State private var importErrors: [AttachmentScope: String] = [:]
    @State private var showPopover = false
    @State private var fileImporterPresented = false
    @State private var photoPickerPresented = false
    @State private var importSnapshot: ImportSnapshot?
    @State private var photoFilterAtImport: PHPickerFilter = .any(of: [.images, .videos])
    @State private var photoLimitAtImport = 10
    @State private var fileTypesAtImport: [UTType] = [.item]
    @State private var photoItems: [PhotosPickerItem] = []
    #if os(iOS)
    @State private var cameraPresented = false
    @State private var cameraSnapshot: ImportSnapshot?
    #endif

    init(scope: AttachmentScope,
         laneName: String,
         supported: Bool,
         attachments: [ThreadAttachment],
         onAdd: @escaping (AttachmentScope, [ThreadAttachment]) -> Void,
         onRemove: @escaping (AttachmentScope, ThreadAttachment) -> Void,
         onImporting: @escaping (AttachmentScope, Bool) -> Void = { _, _ in },
         maximumItems: Int = 10,
         allowedKinds: [String]? = nil,
         messageControls: LaneMessageControls? = nil,
         batchLimit: String? = nil,
         composerBackground: Color = .clear) {
        self.scope = scope
        self.laneName = laneName
        self.supported = supported
        self.attachments = attachments
        self.onAdd = onAdd
        self.onRemove = onRemove
        self.onImporting = onImporting
        self.maximumItems = maximumItems
        self.allowedKinds = allowedKinds
        self.messageControls = messageControls
        self.batchLimit = batchLimit
        self.composerBackground = composerBackground
    }

    static func unsupportedNotice(for laneName: String) -> String {
        "Attachments aren’t available for \(laneName)."
    }

    static func mediaKind(for contentType: UTType) -> String {
        contentType.conforms(to: .image) ? "image"
            : (contentType.conforms(to: .movie) || contentType.conforms(to: .video)) ? "video" : "file"
    }

    static func permits(_ kind: String, allowedKinds: [String]?) -> Bool {
        allowedKinds == nil || allowedKinds?.contains(kind) == true
    }

    static func cameraEnabled(sourceAvailable: Bool, allowedKinds: [String]?) -> Bool {
        sourceAvailable && permits("image", allowedKinds: allowedKinds)
    }

    enum CameraPermission { case capture, request, unavailable }

    static func cameraPermission(_ status: AVAuthorizationStatus) -> CameraPermission {
        switch status {
        case .authorized: return .capture
        case .notDetermined: return .request
        default: return .unavailable
        }
    }

    static func limitationNotice(for laneName: String, supported: Bool,
                                 multiple: Bool, allowedKinds: [String]?) -> String? {
        guard supported else { return unsupportedNotice(for: laneName) }
        if let allowedKinds, allowedKinds.isEmpty { return "No attachment types are enabled." }
        var notices: [String] = []
        if !multiple { notices.append("One attachment per message.") }
        if let allowedKinds, Set(allowedKinds) != Set(["image", "video", "file"]) {
            if allowedKinds == ["image"] { notices.append("Images only.") }
            else { notices.append("Supported attachments: \(allowedKinds.joined(separator: ", ")).") }
        }
        return notices.isEmpty ? nil : notices.joined(separator: " ")
    }

    var body: some View {
        VStack(spacing: 6) {
            if hasDetails { details }
            Self.messageBar(background: composerBackground) {
                addButton
                if let messageControls { messageControls }
            }
        }
        .fileImporter(isPresented: $fileImporterPresented,
                      allowedContentTypes: fileTypesAtImport,
                      allowsMultipleSelection: false,
                      onCompletion: importFileResult)
        .photosPicker(isPresented: $photoPickerPresented,
                      selection: $photoItems,
                      maxSelectionCount: photoLimitAtImport,
                      selectionBehavior: .ordered,
                      matching: photoFilterAtImport,
                      preferredItemEncoding: .current,
                      photoLibrary: .shared())
        .onChange(of: photoItems) { _, items in
            guard !items.isEmpty, let snapshot = importSnapshot else { return }
            photoItems = []
            Task { await importPhotos(items, snapshot: snapshot) }
        }
        #if os(iOS)
        .sheet(isPresented: $cameraPresented) {
            CameraStillPicker { data in
                guard let data, let snapshot = cameraSnapshot else { return }
                Task {
                    onImporting(snapshot.scope, true)
                    defer { onImporting(snapshot.scope, false) }
                    do {
                        try await commit([
                            ImportCandidate(data: data, name: "Camera.jpg", kind: "image", contentType: UTType.jpeg.identifier)
                        ], snapshot: snapshot)
                    } catch {
                        importErrors[snapshot.scope] = error.localizedDescription
                    }
                }
            }
        }
        #endif
    }

    private var limitation: String? {
        let notice = Self.limitationNotice(for: laneName, supported: supported, multiple: maximumItems > 1, allowedKinds: allowedKinds)
        guard supported, maximumItems > 10, allowedKinds?.isEmpty != true else { return notice }
        // Owner request: up to 20 attachments; the display advertises the
        // destination's negotiated cap only when the lane supports it.
        return ["Up to \(maximumItems) attachments per message.", notice].compactMap { $0 }.joined(separator: " ")
    }

    private var hasDetails: Bool {
        !attachments.isEmpty || importingScopes.contains(scope) || limitation != nil || importErrors[scope] != nil || batchLimit != nil
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 4) {
            if !attachments.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 8) {
                        ForEach(attachments) { attachment in attachmentPreview(attachment) }
                        if importingScopes.contains(scope) { importProgress }
                    }
                    .padding(.vertical, 2)
                }
                .scrollIndicators(.hidden)
                .accessibilityIdentifier("attachment-previews")
            } else if importingScopes.contains(scope) {
                importProgress
            }

            if let limitation {
                Text(limitation).font(.caption2).foregroundStyle(.secondary)
            }
            if let message = importErrors[scope] {
                Text(message).font(.caption).foregroundStyle(.red)
                    .accessibilityIdentifier("attachment-import-error")
            }
            if let batchLimit {
                Text(batchLimit).font(.caption).foregroundStyle(.secondary)
                    .accessibilityIdentifier("attachment-limit")
                    .frame(maxWidth: .infinity)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 16)
        .padding(.bottom, 5)
    }

    private var addButton: some View {
        Button { showPopover = true } label: {
            Image(systemName: "plus")
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(supported && hasAttachmentTypes && remainingCount > 0 ? Color.accentColor : Color.secondary)
                .frame(width: 38, height: 38)
                .background(buttonBackground, in: Circle())
        }
        .buttonStyle(.plain)
        .disabled(!supported || !hasAttachmentTypes || remainingCount == 0 || importingScopes.contains(scope))
        .accessibilityLabel("Add photos, videos, or files")
        .accessibilityIdentifier("attachment-add")
        .popover(isPresented: $showPopover, arrowEdge: .bottom) {
            actionPopover
                .presentationCompactAdaptation(.popover)
        }
    }

    static func messageBar<Content: View>(background: Color, @ViewBuilder content: () -> Content) -> some View {
        HStack(alignment: .center, spacing: 10, content: content)
            .padding(.horizontal, 15).padding(.vertical, 7)
            .background(background, in: RoundedRectangle(cornerRadius: 24, style: .continuous))
            .padding(.horizontal, 12).padding(.bottom, 6)
    }

    private var remainingCount: Int {
        max(0, maximumItems - attachments.count)
    }

    private var pickerLimit: Int { max(1, remainingCount) }
    private var photosAvailable: Bool {
        Self.permits("image", allowedKinds: allowedKinds) || Self.permits("video", allowedKinds: allowedKinds)
    }

    private var hasAttachmentTypes: Bool { allowedKinds == nil || allowedKinds?.isEmpty == false }

    private var buttonBackground: Color {
        #if os(iOS)
        Color(uiColor: .secondarySystemBackground)
        #else
        Color(nsColor: .underPageBackgroundColor)
        #endif
    }

    private static func photoFilter(for allowedKinds: [String]?) -> PHPickerFilter {
        var kinds: [PHPickerFilter] = []
        if Self.permits("image", allowedKinds: allowedKinds) { kinds.append(.images) }
        if Self.permits("video", allowedKinds: allowedKinds) { kinds.append(.videos) }
        return .any(of: kinds.isEmpty ? [.images, .videos] : kinds)
    }

    private static func fileTypes(for allowedKinds: [String]?) -> [UTType] {
        guard let allowedKinds else { return [.item] }
        var types: [UTType] = []
        if allowedKinds.contains("image") { types.append(.image) }
        if allowedKinds.contains("video") { types.append(contentsOf: [.movie, .video]) }
        if allowedKinds.contains("file") { types.append(.data) }
        return types.isEmpty ? [.item] : types
    }

    private var importProgress: some View {
        HStack(spacing: 6) {
            ProgressView().controlSize(.mini)
            Text("Preparing…").font(.caption)
        }
        .accessibilityIdentifier("attachment-import-progress")
    }

    private var actionPopover: some View {
        VStack(spacing: 0) {
            actionRow("Camera", symbol: "camera", id: "attachment-camera",
                      enabled: Self.cameraEnabled(sourceAvailable: cameraAvailable, allowedKinds: allowedKinds)) {
                showPopover = false
                beginCamera()
            }
            Divider().padding(.leading, 52)
            actionRow("Photos", symbol: "photo", id: "attachment-photos",
                      enabled: photosAvailable && remainingCount > 0) {
                showPopover = false
                importSnapshot = makeSnapshot()
                photoFilterAtImport = Self.photoFilter(for: allowedKinds)
                photoLimitAtImport = pickerLimit
                importErrors[scope] = nil
                photoItems = []
                photoPickerPresented = true
            }
            Divider().padding(.leading, 52)
            actionRow("Files", symbol: "paperclip", id: "attachment-files",
                      enabled: hasAttachmentTypes && remainingCount > 0) {
                showPopover = false
                importSnapshot = makeSnapshot()
                fileTypesAtImport = Self.fileTypes(for: allowedKinds)
                importErrors[scope] = nil
                fileImporterPresented = true
            }
        }
        .padding(.vertical, 4)
        .frame(width: 220)
        .background(Color.white)
        .foregroundStyle(.black)
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .shadow(color: .black.opacity(0.16), radius: 16, y: 7)
        .accessibilityIdentifier("attachment-actions")
    }

    private func actionRow(_ title: String, symbol: String, id: String, enabled: Bool,
                           action: @escaping () -> Void) -> some View {
        let canChoose = enabled && supported && !importingScopes.contains(scope)
        let ink = canChoose ? Color.black : Color.black.opacity(0.48)
        return Button(action: action) {
            HStack(spacing: 12) {
                Image(systemName: symbol)
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(ink)
                    .frame(width: 34, height: 34)
                    .background(Color.gray.opacity(0.12), in: Circle())
                Text(title).font(.body.weight(.medium)).foregroundStyle(ink)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 12).padding(.vertical, 5)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!canChoose)
        .accessibilityIdentifier(id)
    }

    @ViewBuilder private func attachmentPreview(_ attachment: ThreadAttachment) -> some View {
        HStack(spacing: 7) {
            AttachmentThumbnail(attachment: attachment, scope: scope)
            Text(attachment.name).font(.caption).lineLimit(1).truncationMode(.middle).frame(maxWidth: 120)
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
        .padding(.horizontal, 9).padding(.vertical, 6)
        .background(.quaternary, in: Capsule())
        .accessibilityElement(children: .contain)
    }

    private var cameraAvailable: Bool {
        #if os(iOS)
        UIImagePickerController.isSourceTypeAvailable(.camera)
        #else
        false
        #endif
    }

    #if os(iOS)
    private func beginCamera() {
        let snapshot = makeSnapshot()
        Task { await requestCamera(snapshot) }
    }

    @MainActor private func requestCamera(_ snapshot: ImportSnapshot) async {
        guard UIImagePickerController.isSourceTypeAvailable(.camera) else {
            importErrors[snapshot.scope] = "Camera is unavailable on this device."
            return
        }
        let status = AVCaptureDevice.authorizationStatus(for: .video)
        let granted: Bool
        switch Self.cameraPermission(status) {
        case .capture: granted = true
        case .request: granted = await AVCaptureDevice.requestAccess(for: .video)
        case .unavailable: granted = false
        }
        guard granted else {
            importErrors[snapshot.scope] = "Allow camera access in Settings to take a photo."
            return
        }
        cameraSnapshot = snapshot
        cameraPresented = true
    }
    #endif

    #if !os(iOS)
    private func beginCamera() {}
    #endif

    private struct ImportCandidate: Sendable {
        let data: Data
        let name: String
        let kind: String
        let contentType: String?
    }

    private func importPhotos(_ items: [PhotosPickerItem], snapshot: ImportSnapshot) async {
        importingScopes.insert(snapshot.scope)
        onImporting(snapshot.scope, true)
        defer { importingScopes.remove(snapshot.scope); onImporting(snapshot.scope, false) }
        do {
            // Owner request: up to 20 attachments; enforce the destination's
            // negotiated per-message cap before import/send.
            guard snapshot.existing.count + items.count <= snapshot.maximumItems else {
                throw AttachmentImportError.tooLarge
            }
            var remaining = ThreadAttachmentStore.maximumBytes
            for existing in snapshot.existing {
                guard let size = ThreadAttachmentStore.byteCount(existing, scope: snapshot.scope),
                      (0...remaining).contains(size) else { throw AttachmentImportError.invalidFile }
                remaining -= size
            }
            var candidates: [ImportCandidate] = []
            for item in items {
                guard let data = try await item.loadTransferable(type: Data.self) else {
                    throw AttachmentImportError.invalidFile
                }
                guard data.count <= remaining else { throw AttachmentImportError.tooLarge }
                remaining -= data.count
                let contentType = item.supportedContentTypes.first
                let kind = contentType.map(Self.mediaKind(for:)) ?? "image"
                guard Self.permits(kind, allowedKinds: snapshot.allowedKinds) else { throw AttachmentImportError.unsupportedFile }
                let ext = contentType?.preferredFilenameExtension
                let stem = kind == "video" ? "Video" : "Photo"
                let name = stem + (ext.map { ".\($0)" } ?? (kind == "video" ? ".mov" : ".jpg"))
                candidates.append(ImportCandidate(data: data, name: name, kind: kind,
                                                  contentType: contentType?.identifier))
            }
            try await commit(candidates, snapshot: snapshot)
        } catch {
            importErrors[snapshot.scope] = error.localizedDescription
        }
    }

    private func importFileResult(_ result: Result<[URL], Error>) {
        let snapshot = importSnapshot ?? makeSnapshot()
        switch result {
        case .failure(let error):
            guard !(error is CancellationError) else { return }
            importErrors[snapshot.scope] = error.localizedDescription
        case .success(let urls):
            guard let url = urls.first else { return }
            Task { await importFile(url, snapshot: snapshot) }
        }
    }

    private func importFile(_ url: URL, snapshot: ImportSnapshot) async {
        importingScopes.insert(snapshot.scope)
        onImporting(snapshot.scope, true)
        defer { importingScopes.remove(snapshot.scope); onImporting(snapshot.scope, false) }
        let didAccess = url.startAccessingSecurityScopedResource()
        defer { if didAccess { url.stopAccessingSecurityScopedResource() } }
        do {
            let values = try url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey, .contentTypeKey])
            guard values.isRegularFile == true, let size = values.fileSize, size > 0 else {
                throw AttachmentImportError.invalidFile
            }
            guard size <= ThreadAttachmentStore.maximumBytes else { throw AttachmentImportError.tooLarge }
            guard let contentType = values.contentType else { throw AttachmentImportError.unsupportedFile }
            let kind = Self.mediaKind(for: contentType)
            guard Self.permits(kind, allowedKinds: snapshot.allowedKinds) else { throw AttachmentImportError.unsupportedFile }
            let data = try await Task.detached(priority: .userInitiated) {
                try Data(contentsOf: url, options: [.mappedIfSafe])
            }.value
            try await commit([ImportCandidate(data: data, name: safeFilename(url.lastPathComponent),
                                              kind: kind, contentType: contentType.identifier)],
                             snapshot: snapshot)
        } catch {
            importErrors[snapshot.scope] = error.localizedDescription
        }
    }

    private func commit(_ candidates: [ImportCandidate], snapshot: ImportSnapshot) async throws {
        guard !candidates.isEmpty,
              // Owner request: up to 20 attachments; enforce the destination's
              // negotiated per-message cap before import/send.
              snapshot.existing.count + candidates.count <= snapshot.maximumItems else {
            throw AttachmentImportError.tooLarge
        }
        var total = 0
        for attachment in snapshot.existing {
            guard let size = ThreadAttachmentStore.byteCount(attachment, scope: snapshot.scope), size >= 0,
                  size <= ThreadAttachmentStore.maximumBytes - total else { throw AttachmentImportError.invalidFile }
            total += size
        }
        for candidate in candidates {
            guard !candidate.data.isEmpty else { throw AttachmentImportError.invalidFile }
            guard candidate.data.count <= ThreadAttachmentStore.maximumBytes - total else {
                throw AttachmentImportError.tooLarge
            }
            total += candidate.data.count
        }

        let prepared = try await Task.detached(priority: .userInitiated) {
            var saved: [ThreadAttachment] = []
            do {
                for candidate in candidates {
                    saved.append(try ThreadAttachmentStore.prepare(
                        data: candidate.data, name: candidate.name, kind: candidate.kind,
                        contentType: candidate.contentType, scope: snapshot.scope
                    ))
                }
                return saved
            } catch {
                for attachment in saved { ThreadAttachmentStore.remove(attachment, scope: snapshot.scope) }
                throw error
            }
        }.value
        onAdd(snapshot.scope, prepared)
        importErrors[snapshot.scope] = nil
    }

    private func makeSnapshot() -> ImportSnapshot {
        ImportSnapshot(scope: scope, existing: attachments, maximumItems: maximumItems, allowedKinds: allowedKinds)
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

#if os(iOS)
private struct CameraStillPicker: UIViewControllerRepresentable {
    let onImage: (Data?) -> Void
    @Environment(\.dismiss) private var dismiss

    func makeCoordinator() -> Coordinator { Coordinator(parent: self) }

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let picker = UIImagePickerController()
        picker.sourceType = .camera
        picker.cameraCaptureMode = .photo
        picker.allowsEditing = false
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ controller: UIImagePickerController, context: Context) {}

    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        private let parent: CameraStillPicker
        init(parent: CameraStillPicker) { self.parent = parent }

        func imagePickerController(_ picker: UIImagePickerController,
                                   didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            let data = (info[.originalImage] as? UIImage)?.jpegData(compressionQuality: 0.9)
            parent.onImage(data)
            parent.dismiss()
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
            parent.onImage(nil)
            parent.dismiss()
        }
    }
}
#endif

struct LaneMessageControls: View {
    let laneName: String?
    let draft: Binding<String>
    let focused: FocusState<Bool>.Binding
    let canSend: Bool
    let sendDraft: () -> Void

    var body: some View {
        TextField(laneName.map { "Message \($0)" } ?? "Choose a recipient", text: draft, axis: .vertical)
            .lineLimit(1...6).textFieldStyle(.plain)
            .focused(focused)
            .disabled(laneName == nil)
            .accessibilityIdentifier("lane-composer")
            .onSubmit(sendDraft)
        Button(action: sendDraft) {
            Image(systemName: "arrow.up.circle.fill")
                .font(.system(size: 31)).foregroundStyle(canSend ? Color.accentColor : Color.secondary)
        }
        .accessibilityLabel("Send message to \(laneName ?? "recipient")")
        .accessibilityIdentifier("lane-send")
        .disabled(!canSend)
    }
}
