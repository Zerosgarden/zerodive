// swift-tools-version:6.0
// Builds with the Command Line Tools only (no Xcode):  swift build -c release
// Two executables: the native app (menu bar, glow, caption, hub, hands, onboarding) and the Ear (speech engine).
// The final product names (<APP_NAME>, <APP_NAME>Ear) are given by scripts/build_app.sh when it assembles the .app.
import PackageDescription

let package = Package(
    name: "AssistentApp",
    platforms: [.macOS("26.0")],
    targets: [
        .executableTarget(
            name: "App",
            path: "Sources/App",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
        .executableTarget(
            name: "Ear",
            path: "Sources/Ear",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
