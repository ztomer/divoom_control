// swift-tools-version:6.3
import PackageDescription

// DivoomPreviewWidget.app -- divoom-control's own desktop widgets (WG.5, ZoneWM D-0332/D-0333): one live
// preview widget per paired Divoom panel, each showing what that panel shows, drawn from the daemon's
// own record of the frames it streamed (`divoom-control preview --widget`, divoom_lib/cli_preview.py).
// Drawn by SpaceBarKit, the ONE widget renderer every house app links (engineering rule #9): each
// widget floats where the user left it with no ZoneWM running, and docks to ZoneWM's SpaceBar while
// one runs and the user docked it. The widget only reads: it sends nothing to any panel.
//
//   DivoomPreviewWidgetCore -- finding and running the reader with a deadline, folding each run into
//                              a reading, and the panel set's bookkeeping. Tests reach it.
//   DivoomPreviewWidget     -- the `@main` agent app: one panel and one dock client per widget id.
//
// SpaceBarKit is ONE ZoneWM release (ZoneWM D-0361): the path below is what widget/fetch_spacebarkit.sh
// extracts of the tag SpaceBarKit.pin names. The manifest never reads the pin (SwiftPM caches an
// evaluated manifest by its text); adopting a newer kit is a deliberate edit of the pin.
let settings: [SwiftSetting] = [.swiftLanguageMode(.v6)]

let package = Package(
    name: "DivoomPreviewWidget",
    platforms: [.macOS(.v14)],
    dependencies: [
        .package(path: ".pins/SpaceBarKit")
    ],
    targets: [
        .target(
            name: "DivoomPreviewWidgetCore",
            dependencies: [.product(name: "SpaceBarKit", package: "SpaceBarKit")],
            swiftSettings: settings
        ),
        .executableTarget(
            name: "DivoomPreviewWidget",
            dependencies: ["DivoomPreviewWidgetCore", .product(name: "SpaceBarKit", package: "SpaceBarKit")],
            swiftSettings: settings
        ),
        .testTarget(
            name: "DivoomPreviewWidgetCoreTests",
            dependencies: ["DivoomPreviewWidgetCore", .product(name: "SpaceBarKit", package: "SpaceBarKit")],
            swiftSettings: settings
        )
    ]
)
