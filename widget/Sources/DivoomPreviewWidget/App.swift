// App.swift -- DivoomPreviewWidget.app: divoom-control's desktop widgets (WG.5), an agent app with no Dock
// icon. One SpaceBarKit panel per paired Divoom panel, each showing what that panel shows, from the
// daemon's own record of the frames it streamed (`screen_previews`, the same answer
// `divoom-control preview --widget` prints). Each widget floats
// where the user left it with no ZoneWM running and, docked by the user, rides ZoneWM's SpaceBar while
// one runs (SpaceBarKit's dock client, D-0333). The app only reads: nothing here writes to a panel.

import AppKit
import DivoomPreviewWidgetCore
import os
import ServiceManagement
import SpaceBarKit
import SpaceBarProtocol
import SwiftUI

@main
@MainActor
enum DivoomPreviewWidgetMain {
    static func main() {
        let app = NSApplication.shared
        let delegate = WidgetAppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(WidgetSettings.activation)
        app.run()
    }
}

/// What the user chose, kept in the app's own defaults: the frame, and which widgets are docked.
enum WidgetSettings {
    static let frameKey = "frame"
    static let dockedKey = "dockedWidgets"
    static let appearanceKey = "appearance"
    static let activationKey = "activation"

    static var frame: PanelFrameStyle {
        get { PanelFrameStyle.resolve(UserDefaults.standard.string(forKey: frameKey)) }
        set { UserDefaults.standard.set(newValue.rawValue, forKey: frameKey) }
    }

    /// Docked is per widget, keyed by the widget id (the panel's stable id), never a session id.
    static func docked(_ id: String) -> Bool {
        (UserDefaults.standard.stringArray(forKey: dockedKey) ?? []).contains(id)
    }

    static func setDocked(_ id: String, _ docked: Bool) {
        var ids = Set(UserDefaults.standard.stringArray(forKey: dockedKey) ?? [])
        if docked { ids.insert(id) } else { ids.remove(id) }
        UserDefaults.standard.set(ids.sorted(), forKey: dockedKey)
    }

    /// `-activation regular` gives the app a Dock icon for that launch, so an on-screen check can reach
    /// the panels; unset, the widget is an agent app, as it ships.
    static var activation: NSApplication.ActivationPolicy {
        UserDefaults.standard.string(forKey: activationKey) == "regular" ? .regular : .accessory
    }

    /// `-appearance light|dark` pins the app's appearance (a screenshot of each); unset follows the system.
    static var appearance: NSAppearance? {
        switch UserDefaults.standard.string(forKey: appearanceKey) {
        case "light": return NSAppearance(named: .aqua)
        case "dark": return NSAppearance(named: .darkAqua)
        default: return nil
        }
    }
}

/// The controls every panel's menu shares: one observed value, so no menu shows an old state.
@MainActor
final class AppModel: ObservableObject {
    @Published var frame = WidgetSettings.frame
    @Published var busy = false
    @Published var login: LoginItemControl = .toggle(isOn: false)
    @Published var loginFault: String?
}

/// One widget's reading.
@MainActor
final class PreviewModel: ObservableObject {
    @Published var widget: WidgetReading.Widget
    @Published var taken: Date
    @Published var docked: Bool
    weak var panel: WidgetPanel?
    /// What the reading said; `widget` is it as drawn now (one frame of an animation).
    private(set) var source: WidgetReading.Widget
    private var animation: Task<Void, Never>?

    init(widget: WidgetReading.Widget, taken: Date, docked: Bool) {
        self.widget = widget
        self.source = widget
        self.taken = taken
        self.docked = docked
        play(widget)
    }

    /// Draw `reading`; a GIF of several frames is played at its own delays (DV.WIDGETGIFFRAMES), since
    /// SpaceBarKit's image shows a GIF's first frame only. An unchanged reading is not replayed.
    func play(_ reading: WidgetReading.Widget) {
        source = reading
        animation?.cancel()
        animation = nil
        guard let url = reading.image?.dataURL, let gif = GifAnimation(dataURL: url) else {
            if widget != reading { widget = reading }
            return
        }
        widget = gif.widget(reading, frame: 0)
        animation = Task { @MainActor [weak self] in
            let clock = ContinuousClock()
            let start = clock.now
            var elapsed: TimeInterval { (clock.now - start) / .seconds(1) }
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(gif.untilNext(after: elapsed)))
                guard !Task.isCancelled, let self else { return }
                self.widget = gif.widget(reading, frame: gif.index(at: elapsed))
            }
        }
    }

    func stop() {
        animation?.cancel()
        animation = nil
    }
}

struct WidgetActions {
    let refresh: @MainActor () -> Void
    let setFrame: @MainActor (PanelFrameStyle) -> Void
    let dock: @MainActor (String) -> Void
    let float: @MainActor (String) -> Void
    let setLogin: @MainActor (Bool) -> Void
    let approveLogin: @MainActor () -> Void
}

/// A panel's root: SpaceBarKit's panel view of this widget's reading, and the controls on its menu.
struct PreviewRoot: View {
    @ObservedObject var model: PreviewModel
    @ObservedObject var app: AppModel
    let actions: WidgetActions

    var body: some View {
        face
            .contextMenu {
                if app.busy { Text("Reading the Divoom daemon now") } else { Button("Read Now", action: actions.refresh) }
                Divider()
                if let panel = model.panel {
                    WidgetPanelMenuSection(panel: panel, frame: Binding(get: { app.frame }, set: actions.setFrame),
                                           dock: { actions.dock(model.widget.id) },
                                           float: { actions.float(model.widget.id) })
                }
                Divider()
                switch app.login {
                case .toggle(let enabled):
                    Toggle("Open at Login", isOn: Binding(get: { enabled }, set: actions.setLogin))
                case .approve:
                    Button("Open at Login: Allow in Login Items...", action: actions.approveLogin)
                }
                if let fault = app.loginFault { Text(fault) }
                Divider()
                Button("Open Divoom") {
                    if let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: PreviewFold.owner) {
                        NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration())
                    }
                }
                Button("Quit Divoom Preview Widgets") { NSApp.terminate(nil) }
            }
    }
}

extension PreviewRoot {
    /// A fresh preview is its picture, pixel for pixel, in the kit's face; every other state is the
    /// kit's own view (PreviewPicture says why).
    @ViewBuilder var face: some View {
        let widget = model.widget
        if PreviewPicture.drawsPicture(widget), let url = widget.image?.dataURL,
           let data = PreviewPicture.bytes(url), let picture = NSImage(data: data) {
            WidgetPanelFace(frame: app.frame) {
                Image(nsImage: picture)
                    .resizable()
                    .interpolation(.none)
                    .scaledToFit()
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .accessibilityLabel(widget.tip ?? widget.headline)
            }
            .widgetHelp(widget.tip ?? widget.headline)
        } else {
            WidgetPanelView(widget: widget, taken: model.taken, frame: app.frame)
        }
    }
}

/// One open widget: its panel, its dock client and its reading.
@MainActor
final class OpenWidget {
    let panel: WidgetPanel
    let dock: SpaceBarDockClient
    let model: PreviewModel

    init(panel: WidgetPanel, dock: SpaceBarDockClient, model: PreviewModel) {
        self.panel = panel
        self.dock = dock
        self.model = model
    }
}

@MainActor
final class WidgetAppDelegate: NSObject, NSApplicationDelegate {
    private let app = AppModel()
    private var open: [String: OpenWidget] = [:]
    private var order: [String] = []
    private var latest: Result<WidgetReading, ReaderFault>?
    private var lastGood: WidgetReading?
    private var reading = false
    private var timer: Timer?
    private let loginItem = LoginItem(service: BundledLoginItem(MainAppLoginItem(), bundle: Bundle.main.bundleURL,
                                                                bundleID: Bundle.main.bundleIdentifier))
    private lazy var actions = WidgetActions(
        refresh: { [weak self] in self?.refresh() },
        setFrame: { [weak self] in self?.setFrame($0) },
        dock: { [weak self] in self?.setDocked($0, true) },
        float: { [weak self] in self?.setDocked($0, false) },
        setLogin: { [weak self] in self?.setLogin($0) },
        approveLogin: { [weak self] in self?.loginItem.approve() })

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.appearance = WidgetSettings.appearance
        show(PreviewFold.shown(latest: nil, lastGood: nil))
        loginItem.launched()
        showLogin()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: PreviewFold.refresh, repeats: true) { _ in
            MainActor.assumeIsolated { self.refresh() }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        open.values.forEach { $0.dock.stop() }
    }

    /// Opened again: every hidden panel comes back floating, so no widget is out of reach.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        for (id, widget) in open {
            if widget.dock.placement == .hidden { setDocked(id, false) }
            widget.panel.orderFrontRegardless()
        }
        return false
    }

    /// One read at a time: a tick while a read is under way waits for its answer (single flight).
    private func refresh() {
        guard !reading else { return }
        reading = true
        app.busy = true
        Task {
            let run = await Self.askDaemon()
            reading = false
            app.busy = false
            latest = run.reading(taken: Date().timeIntervalSince1970)
            if case let .success(good) = latest { lastGood = good }
            show(PreviewFold.shown(latest: latest, lastGood: lastGood))
        }
    }

    private nonisolated static func askDaemon() async -> DaemonRun {
        await withCheckedContinuation { continuation in
            DispatchQueue.global(qos: .utility).async {
                let path = DaemonSocket.path(environment: ProcessInfo.processInfo.environment)
                continuation.resume(returning: DaemonSocket.ask(path: path, timeout: PreviewFold.timeout))
            }
        }
    }

    private func show(_ reading: WidgetReading) {
        let taken = Date(timeIntervalSince1970: reading.taken)
        let plan = PanelSet.plan(open: order, reading: reading)
        for id in plan.close {
            guard let widget = open.removeValue(forKey: id) else { continue }
            widget.dock.stop()
            widget.model.stop()
            widget.panel.close()
            order.removeAll { $0 == id }
        }
        for widget in plan.update {
            guard let model = open[widget.id]?.model else { continue }
            // An unchanged reading is not re-applied, so an animated preview does not restart.
            if model.source != widget { model.play(widget) }
            if model.taken != taken { model.taken = taken }
        }
        for widget in plan.create { create(widget, taken: taken) }
    }

    private func create(_ widget: WidgetReading.Widget, taken: Date) {
        let id = widget.id
        let model = PreviewModel(widget: widget, taken: taken,
                                 docked: PanelSet.rides(id, chosen: WidgetSettings.docked(id)))
        let panel = WidgetPanel(id: id, content: PreviewRoot(model: model, app: app, actions: actions))
        model.panel = panel
        if !panel.hasRememberedPlace { place(panel, index: order.count) }
        let dock = SpaceBarDockClient(id: id, rides: model.docked) { [weak self] placement in
            self?.open[id]?.panel.apply(placement)
        }
        panel.ride(dock)
        panel.onLand = { [weak self] _ in self?.landed(id) }
        open[id] = OpenWidget(panel: panel, dock: dock, model: model)
        order.append(id)
        dock.start()
        if model.docked { dock.join() }
        panel.orderFrontRegardless()
    }

    /// A new widget's first place: down the right of the main screen, clear of the menu bar, one cell
    /// below the last.
    private func place(_ panel: WidgetPanel, index: Int) {
        guard let visible = NSScreen.main?.visibleFrame else { return }
        let margin: CGFloat = 16
        let top = visible.maxY - margin - CGFloat(index + 1) * panel.size.height - CGFloat(index) * 8
        panel.place(at: NSPoint(x: visible.maxX - panel.size.width - margin, y: max(visible.minY + margin, top)))
    }

    /// A drag was let go: whether the widget rides the SpaceBar is now its dock client's answer.
    private func landed(_ id: String) {
        guard let widget = open[id] else { return }
        if widget.dock.rides, !PanelSet.rides(id, chosen: true) { widget.dock.leave() }
        WidgetSettings.setDocked(id, widget.dock.rides)
        widget.model.docked = widget.dock.rides
    }

    private func setDocked(_ id: String, _ chosen: Bool) {
        guard let widget = open[id] else { return }
        let docked = PanelSet.rides(id, chosen: chosen)
        WidgetSettings.setDocked(id, docked)
        widget.model.docked = docked
        if docked { widget.dock.join() } else { widget.dock.leave() }
    }

    private func setFrame(_ style: PanelFrameStyle) {
        WidgetSettings.frame = style
        app.frame = style
    }

    private func setLogin(_ enabled: Bool) {
        loginItem.set(enabled)
        showLogin()
    }

    private func showLogin() {
        app.login = loginItem.control
        app.loginFault = loginItem.fault
        let line = String(describing: loginItem.control) + (loginItem.fault.map { "; \($0)" } ?? "")
        Self.log.notice("login item: \(line, privacy: .public)")
    }

    private static let log = Logger(subsystem: Bundle.main.bundleIdentifier ?? "DivoomPreviewWidget", category: "login-item")
}

/// The app as a login item: ServiceManagement's main-app service.
@MainActor
final class MainAppLoginItem: LoginItemService {
    var status: LoginItemStatus {
        switch SMAppService.mainApp.status {
        case .enabled: return .enabled
        case .requiresApproval: return .requiresApproval
        case .notRegistered: return .notRegistered
        case .notFound: return .notFound
        @unknown default: return .notFound
        }
    }

    func register() throws { try SMAppService.mainApp.register() }
    func unregister() throws { try SMAppService.mainApp.unregister() }
    func openSettings() { SMAppService.openSystemSettingsLoginItems() }
}
