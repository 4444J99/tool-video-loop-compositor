// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "simvltanea-mac",
    platforms: [.macOS(.v13)],
    products: [
        .library(name: "SimvltaneaKit", targets: ["SimvltaneaKit"]),
        .executable(name: "simvltanea-mac", targets: ["SimvltaneaMac"]),
        .executable(name: "simv-library", targets: ["SimvLibrary"]),
        .executable(name: "simv-tests", targets: ["SimvTests"]),
        .executable(name: "simv-originals", targets: ["SimvOriginals"]),
    ],
    targets: [
        // Standalone, with its Info.plist embedded so macOS can read the Photos usage description from the binary.
        .executableTarget(name: "SimvOriginals", dependencies: ["SimvProbeRule"], path: "sources/originals",
                          linkerSettings: [.unsafeFlags(["-Xlinker", "-sectcreate", "-Xlinker", "__TEXT",
                                                         "-Xlinker", "__info_plist", "-Xlinker",
                                                         "\(Context.packageDirectory)/originals_info.plist"])]),
        .target(name: "SimvProbeRule", path: "sources/probe-rule"),
        .target(name: "SimvltaneaKit", path: "sources/kit"),
        .executableTarget(name: "SimvltaneaMac", dependencies: ["SimvltaneaKit"], path: "sources/app"),
        .executableTarget(name: "SimvLibrary", dependencies: ["SimvltaneaKit"], path: "sources/tool"),
        // The Command Line Tools ship no XCTest, so the suite is a self-contained executable: `swift run simv-tests`.
        .executableTarget(name: "SimvTests", dependencies: ["SimvltaneaKit", "SimvProbeRule"],
                          path: "tests/kit"),
    ]
)
