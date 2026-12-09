// swift-tools-version: 5.9
import PackageDescription

var products: [Product] = [.library(name: "MaironCore", targets: ["MaironCore"])]
var targets: [Target] = [
    .target(name: "MaironCore"),
    .testTarget(name: "MaironCoreTests", dependencies: ["MaironCore"])
]
#if os(macOS)
products.append(.executable(name: "Mairon", targets: ["Mairon"]))
targets.append(.executableTarget(name: "Mairon", dependencies: ["MaironCore"]))
#endif

let package = Package(
    name: "Mairon",
    platforms: [.macOS(.v14), .iOS(.v17)],
    products: products,
    targets: targets
)
