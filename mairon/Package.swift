// swift-tools-version: 5.9
import PackageDescription

var products: [Product] = [.library(name: "MaironCore", targets: ["MaironCore"])]
var targets: [Target] = [
    .target(name: "MaironCore"),
    .testTarget(name: "MaironCoreTests", dependencies: ["MaironCore"])
]
#if os(macOS)
products.append(.executable(name: "MaironDesktop", targets: ["MaironDesktop"]))
targets.append(.executableTarget(name: "MaironDesktop", dependencies: ["MaironCore"], path: "Sources/Mairon"))
#endif

let package = Package(
    name: "Mairon",
    platforms: [.macOS(.v14), .iOS(.v17)],
    products: products,
    targets: targets
)
