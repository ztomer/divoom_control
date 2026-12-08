// LoginItemHome.swift -- DV.WIDGETTERMINAL (docs/ROADMAP.md P5.18): only the bundled app registers itself
// as a login item.
//
// `SMAppService.mainApp` registers whatever executable calls it. A bare build of the widget (a `swift
// build` product run by hand or by a test) that reached SpaceBarKit's first-launch registration left a
// login item whose URL is that bare executable (read 2026-12-08 in `sfltool dumpbtm`: a lane's
// `.build/out/Products/Debug/DivoomPreviewWidget`), and macOS opens a bare executable at login in a
// Terminal window, showing nothing. The registration is refused at its one seam instead: a copy not
// inside an app bundle never registers, and says why in the menu's fault line (house rule #12).
// Unregistering stays allowed, so a bare copy can still clear its own stale item.

import Foundation
import SpaceBarKit

public enum LoginItemHome {
    /// Why the copy at `bundle` may not register itself as a login item, or nil when it may.
    public static func refusal(bundle: URL, bundleID: String?) -> String? {
        guard bundle.pathExtension == "app", let bundleID, !bundleID.isEmpty else {
            return "this copy of the widget is not inside an app bundle (\(bundle.path)); macOS would open it "
                + "at login in a Terminal window, so only Divoom Preview Widgets.app opens at login"
        }
        return nil
    }
}

/// A refused registration, in words.
public struct LoginItemRefused: LocalizedError, Equatable {
    public let why: String
    public var errorDescription: String? { why }
}

/// The app's login item service, refusing to register a copy that is not an app bundle.
@MainActor
public final class BundledLoginItem: LoginItemService {
    private let inner: LoginItemService
    private let refusal: String?

    public init(_ inner: LoginItemService, bundle: URL, bundleID: String?) {
        self.inner = inner
        self.refusal = LoginItemHome.refusal(bundle: bundle, bundleID: bundleID)
    }

    public var status: LoginItemStatus { inner.status }

    public func register() throws {
        if let refusal { throw LoginItemRefused(why: refusal) }
        try inner.register()
    }

    public func unregister() throws { try inner.unregister() }

    public func openSettings() { inner.openSettings() }
}
