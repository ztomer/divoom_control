// LoginItemHomeTests.swift -- DV.WIDGETTERMINAL: only the bundled app registers itself as a login item.
// A bare build of the widget binary that registered `SMAppService.mainApp` left a login item whose URL
// is that bare executable, and macOS opens a bare executable at login in a Terminal window.

import DivoomPreviewWidgetCore
import Foundation
import SpaceBarKit
import Testing

@MainActor
private final class FakeService: LoginItemService {
    var status: LoginItemStatus = .notFound
    var registered = 0
    var unregistered = 0
    func register() throws { registered += 1; status = .enabled }
    func unregister() throws { unregistered += 1; status = .notRegistered }
    func openSettings() {}
}

private final class Flags: LoginItemFlags {
    var values: [String: Bool] = [:]
    func bool(forKey key: String) -> Bool { values[key] ?? false }
    func set(_ value: Bool, forKey key: String) { values[key] = value }
}

private let app = URL(fileURLWithPath: "/Applications/Divoom.app/Contents/Helpers/Divoom Preview Widgets.app")
private let bare = URL(fileURLWithPath: "/Users/u/divoom-control/widget/.build/out/Products/Debug")

@MainActor
@Suite struct LoginItemHomeTests {
    @Test func onlyAnAppBundleWithAnIdentifierMayRegister() {
        #expect(LoginItemHome.refusal(bundle: app, bundleID: "com.divoom.control.PreviewWidgets") == nil)
        let bareWhy = LoginItemHome.refusal(bundle: bare, bundleID: nil)
        #expect(bareWhy?.contains("not inside an app bundle") == true, "\(bareWhy ?? "nil")")
        #expect(bareWhy?.contains("Terminal") == true)
        #expect(LoginItemHome.refusal(bundle: app, bundleID: nil) != nil)
    }

    @Test func aBareBinarysFirstLaunchRegistersNothingAndSaysWhy() {
        let inner = FakeService()
        let item = LoginItem(service: BundledLoginItem(inner, bundle: bare, bundleID: nil), defaults: Flags())
        item.launched()
        #expect(inner.registered == 0)
        #expect(item.fault?.contains("not inside an app bundle") == true, "\(item.fault ?? "nil")")
    }

    @Test func theBundledAppsFirstLaunchStillRegisters() {
        let inner = FakeService()
        let item = LoginItem(service: BundledLoginItem(inner, bundle: app, bundleID: "com.divoom.control.PreviewWidgets"),
                             defaults: Flags())
        item.launched()
        #expect(inner.registered == 1)
        #expect(item.fault == nil)
    }

    @Test func aBareBinaryMayStillClearARegistration() throws {
        let inner = FakeService()
        try BundledLoginItem(inner, bundle: bare, bundleID: nil).unregister()
        #expect(inner.unregistered == 1)
    }
}

@Suite struct PlaceholderDockTests {
    /// The no-panel placeholder never rides the SpaceBar: it closes once a panel is listed, and a
    /// docked Loading tile would sit beside the real panels until it did.
    @Test func thePlaceholderNeverDocksAndARealPanelKeepsItsChoice() {
        #expect(!PanelSet.rides(PreviewFold.placeholderID, chosen: true))
        #expect(PanelSet.rides("com.divoom.control.preview.aa-00", chosen: true))
        #expect(!PanelSet.rides("com.divoom.control.preview.aa-00", chosen: false))
    }
}
