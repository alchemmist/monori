// swift-tools-version: 5.9
import Foundation
import PackageDescription

// Cargo supplies the Swift API matching the linked Tauri crate.
guard let tauri = ProcessInfo.processInfo.environment["DEP_TAURI_IOS_LIBRARY_PATH"] else {
    fatalError("Build MonoriBridge through the Tauri iOS target.")
}
let package = Package(
    name: "MonoriBridge",
    platforms: [.iOS(.v16), .macOS(.v14)],
    products: [.library(name: "MonoriBridge", type: .static, targets: ["MonoriBridge"])],
    dependencies: [
        .package(name: "Tauri", path: tauri),
        .package(name: "MonoriIOS", path: "../../ios"),
    ],
    targets: [
        .target(name: "MonoriBridge", dependencies: ["Tauri", "MonoriIOS"])
    ]
)
