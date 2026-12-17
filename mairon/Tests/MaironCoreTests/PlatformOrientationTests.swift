import XCTest

/// Guards the App Store validation rule that an app targeting iPad (TARGETED_DEVICE_FAMILY contains 2)
/// declares all four iPad interface orientations (or opts out of multitasking), which the generated
/// Info.plist only does when these build settings are present in every app configuration.
final class PlatformOrientationTests: XCTestCase {
    private func projectText() throws -> String {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Mairon.xcodeproj/project.pbxproj")
        return try String(contentsOf: url, encoding: .utf8)
    }

    func testEveryIPadAppConfigurationDeclaresAllFourOrientations() throws {
        let text = try projectText()
        let blocks = text.components(separatedBy: "buildSettings = {").dropFirst()
        let appBlocks = blocks.filter { $0.contains("PRODUCT_BUNDLE_IDENTIFIER = local.mairon.prototype;") }
        XCTAssertEqual(appBlocks.count, 2, "expected Debug and Release app configurations")
        for block in appBlocks {
            let settings = String(block.prefix(while: { $0 != "}" }))
            XCTAssertTrue(settings.contains("TARGETED_DEVICE_FAMILY = \"1,2\""))
            guard let line = settings.split(separator: "\n").first(where: { $0.contains("UISupportedInterfaceOrientations_iPad") }) else {
                return XCTFail("missing iPad orientations")
            }
            for o in ["Portrait", "PortraitUpsideDown", "LandscapeLeft", "LandscapeRight"] {
                XCTAssertTrue(line.contains("UIInterfaceOrientation\(o) ") || line.contains("UIInterfaceOrientation\(o)\""), o)
            }
            // iPhone is intentionally untouched: the prior effective Info.plist had no iPhone orientation key.
            XCTAssertFalse(settings.contains("UISupportedInterfaceOrientations_iPhone"))
        }
    }
}
