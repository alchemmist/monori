// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "MonoriIOS",
    platforms: [.iOS(.v15), .macOS(.v14)],
    products: [.library(name: "MonoriIOS", targets: ["MonoriIOS"])],
    targets: [
        .target(name: "MonoriIOS", path: "native"),
        .testTarget(name: "TransportTests", dependencies: ["MonoriIOS"], path: "tests"),
    ]
)
