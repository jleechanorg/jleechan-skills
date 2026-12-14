import AppKit
import Foundation
import MaironCore
import SwiftUI
import UniformTypeIdentifiers

/// Standalone off-device checks compiled with AttachmentComposer.swift.
/// These exercise the real local preparation and render helpers without a simulator or network.
@main
struct AttachmentComposerSyntheticTests {
    @MainActor
    static func main() throws {
        try storageAndUploadRoundTripIsLaneScoped()
        try preparationRejectsInvalidInputs()
        try orderedBatchAndCameraGates()
        try mediaClassificationAndRendering()
        try unsupportedComposerRendersItsLimitation()
        print("AttachmentComposer synthetic tests passed (5)")
    }

    private static func require(_ condition: @autoclosure () -> Bool, _ message: String) {
        guard condition() else { fatalError("FAILED: \(message)") }
    }

    private static func storageAndUploadRoundTripIsLaneScoped() throws {
        let origin = "https://synthetic.example.invalid"
        let instinct = AttachmentScope(origin: origin, laneID: "instinct")
        let linux = AttachmentScope(origin: origin, laneID: "linux")
        let otherOrigin = AttachmentScope(origin: "https://other.example.invalid", laneID: "instinct")
        let bytes = Data((0..<4096).map { UInt8($0 % 251) })
        let attachment = try ThreadAttachmentStore.prepare(
            data: bytes, name: "synthetic-image.png", kind: "image",
            contentType: UTType.png.identifier, scope: instinct
        )
        let second = try ThreadAttachmentStore.prepare(
            data: Data([9, 8, 7]), name: "second.mov", kind: "video",
            contentType: UTType.mpeg4Movie.identifier, scope: instinct
        )
        let file = try ThreadAttachmentStore.fileURL(for: attachment, scope: instinct)
        let originDirectory = file.deletingLastPathComponent().deletingLastPathComponent()
        defer {
            ThreadAttachmentStore.remove(attachment, scope: instinct)
            ThreadAttachmentStore.remove(second, scope: instinct)
            try? FileManager.default.removeItem(at: originDirectory)
        }

        require(ThreadAttachmentStore.contains(attachment, scope: instinct), "prepared file exists")
        let restoredBytes = try ThreadAttachmentStore.read(attachment, scope: instinct)
        require(restoredBytes == bytes, "prepared bytes round trip")
        let upload = try ThreadAttachmentStore.upload(attachment, scope: instinct)
        require(upload == ChatUpload(name: attachment.name, kind: "image", data: bytes),
                "upload carries exact name, kind, and bytes")
        let batch = try ThreadAttachmentStore.uploads([attachment, second], scope: instinct)
        require(batch.map(\.name) == ["synthetic-image.png", "second.mov"] &&
                batch.map(\.data) == [bytes, Data([9, 8, 7])],
                "mixed photo/video batch preserves selected order and each payload")
        require((try? ThreadAttachmentStore.read(attachment, scope: linux)) == nil,
                "lane scope prevents cross-lane reads")
        require((try? ThreadAttachmentStore.read(attachment, scope: otherOrigin)) == nil,
                "origin scope prevents cross-origin reads")

        require(file.lastPathComponent == attachment.id.uuidString.lowercased(),
                "stored file name is the unique attachment ID")
        require(!file.path.contains("synthetic.example.invalid") && !file.path.contains("instinct"),
                "private path contains hashed scopes")
        let permissions = try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? NSNumber
        require(permissions?.intValue == 0o600, "Mac file permissions are owner-only")
        let fileValues = try file.resourceValues(forKeys: [.isExcludedFromBackupKey])
        require(fileValues.isExcludedFromBackup == true, "attachment file is excluded from backups")

        let suiteName = "AttachmentComposerSynthetic-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        let metadataKey = ThreadAttachmentStore.metadataKey(scope: instinct, purpose: "draft")
        let otherKey = ThreadAttachmentStore.metadataKey(scope: linux, purpose: "draft")
        require(metadataKey != otherKey && !metadataKey.contains("synthetic.example.invalid"),
                "metadata keys are origin and lane scoped without revealing either")
        let encoded = try JSONEncoder().encode([attachment])
        defaults.set(encoded, forKey: metadataKey)
        let decoded = try JSONDecoder().decode([ThreadAttachment].self, from: defaults.data(forKey: metadataKey)!)
        require(decoded == [attachment], "draft metadata restores without attachment bytes")
        require(!String(decoding: encoded, as: UTF8.self).contains(bytes.base64EncodedString()),
                "defaults metadata does not include file content")
        defaults.removePersistentDomain(forName: suiteName)
    }

    private static func preparationRejectsInvalidInputs() throws {
        let scope = AttachmentScope(origin: "https://synthetic.example.invalid", laneID: "vision")
        require((try? ThreadAttachmentStore.prepare(data: Data(), name: "empty.txt", kind: "file",
                                                    contentType: UTType.plainText.identifier, scope: scope)) == nil,
                "empty attachment is rejected")
        require((try? ThreadAttachmentStore.prepare(data: Data([1]), name: "../secret", kind: "file",
                                                    contentType: UTType.data.identifier, scope: scope)) == nil,
                "path traversal name is rejected")
        require((try? ThreadAttachmentStore.prepare(data: Data([1]), name: "bad.bin", kind: "audio",
                                                    contentType: UTType.audio.identifier, scope: scope)) == nil,
                "unsupported media kind is rejected")
        let oversized = Data(repeating: 7, count: ThreadAttachmentStore.maximumBytes + 1)
        require((try? ThreadAttachmentStore.prepare(data: oversized, name: "large.bin", kind: "file",
                                                    contentType: UTType.data.identifier, scope: scope)) == nil,
                "32 MB limit is enforced before storage")
    }

    private static func mediaClassificationAndRendering() throws {
        require(AttachmentComposer.mediaKind(for: .png) == "image", "image media classification")
        require(AttachmentComposer.mediaKind(for: .mpeg4Movie) == "video", "video media classification")
        require(AttachmentComposer.mediaKind(for: .plainText) == "file", "generic file classification")
        require(AttachmentThumbnail.symbol(for: "image") == "photo", "photo fallback rendering symbol")
        require(AttachmentThumbnail.symbol(for: "video") == "video", "video rendering symbol")
        require(AttachmentThumbnail.symbol(for: "file") == "doc", "file rendering symbol")

        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1, pixelsHigh: 1,
                                      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                                      isPlanar: false, colorSpaceName: .deviceRGB,
                                      bytesPerRow: 0, bitsPerPixel: 0)!
        bitmap.bitmapData?.initialize(repeating: 0, count: 4)
        let imageData = bitmap.representation(using: .png, properties: [:])!
        require(AttachmentThumbnail.renderedImage(from: imageData) != nil,
                "synthetic image data follows the image rendering path")
    }

    private static func orderedBatchAndCameraGates() throws {
        require(AttachmentComposer.maximumItems(multiple: true) == 10,
                "multi picker caps selection at ten")
        require(AttachmentComposer.maximumItems(multiple: false) == 1,
                "single-attachment lane caps selection at one")
        require(AttachmentComposer.permits("image", allowedKinds: ["image"]),
                "images-only lane permits photos")
        require(!AttachmentComposer.permits("video", allowedKinds: ["image"]),
                "images-only lane excludes video from pickers and files")
        require(AttachmentComposer.cameraPermission(.denied) == .unavailable, "denied camera cannot open")
        require(AttachmentComposer.cameraPermission(.restricted) == .unavailable, "restricted camera cannot open")
        require(AttachmentComposer.cameraPermission(.notDetermined) == .request, "only first use requests permission")
        require(AttachmentComposer.cameraPermission(.authorized) == .capture, "authorized camera can capture")
        require(!AttachmentComposer.cameraEnabled(sourceAvailable: false, allowedKinds: nil),
                "camera row disables when hardware source is unavailable")
        require(!AttachmentComposer.cameraEnabled(sourceAvailable: true, allowedKinds: ["video"]),
                "camera row disables when lane cannot accept images")
        require(AttachmentComposer.cameraEnabled(sourceAvailable: true, allowedKinds: ["image"]),
                "camera row enables for available still-image destinations")
        require(AttachmentComposer.limitationNotice(for: "Vision", supported: true,
                                                    multiple: false, allowedKinds: ["image"])
            == "One attachment per message. Images only.",
            "single images-only destination shows both restrictions")
        require(AttachmentComposer.limitationNotice(for: "Text", supported: false,
                                                    multiple: true, allowedKinds: nil)
            == "Attachments aren’t available for Text.",
            "unsupported destination has a clear limitation")

        let scope = AttachmentScope(origin: "https://synthetic.example.invalid", laneID: "batch")
        let one = ThreadAttachment(id: UUID(), name: "one", kind: "file", byteCount: 16 * 1024 * 1024 + 1)
        let two = ThreadAttachment(id: UUID(), name: "two", kind: "file", byteCount: 16 * 1024 * 1024 + 1)
        require((try? ThreadAttachmentStore.uploads([one, two], scope: scope)) == nil,
                "32 MB total batch cap applies across files")
    }

    @MainActor
    private static func unsupportedComposerRendersItsLimitation() throws {
        let view = AttachmentComposer(
            scope: AttachmentScope(origin: "https://synthetic.invalid", laneID: "text-only"),
            laneName: "Text only", supported: false, attachments: [],
            onAdd: { _, _ in }, onRemove: { _, _ in }
        )
        require(AttachmentComposer.unsupportedNotice(for: "Text only")
            == "Attachments aren’t available for Text only.",
            "unsupported lane provides an explicit limitation")
        let renderer = ImageRenderer(content: view.frame(width: 360, height: 80))
        renderer.scale = 1
        require(renderer.cgImage != nil, "unsupported composer SwiftUI view renders on macOS")
    }
}
