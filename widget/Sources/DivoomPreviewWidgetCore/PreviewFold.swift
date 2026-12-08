// PreviewFold.swift -- what the panels show: the latest run folded with the last good reading, and the
// panel set's bookkeeping from one reading to the next.
//
// Honest placeholders (house rule #12): before the first answer, one Loading placeholder; a failure
// with nothing good before it, one placeholder saying why; a failure after a good reading keeps every
// preview as Stale, saying why, never a blank image that looks like data.

import Foundation
import SpaceBarProtocol

public enum PreviewFold {
    /// The widget namespace: the Divoom app's bundle id (divoom_lib/cli_preview.py OWNER).
    public static let owner = "com.divoom.control"
    /// The one placeholder while there is no panel to speak for (the reader's own no-panel id).
    public static let placeholderID = "com.divoom.control.preview"
    /// How often the daemon's record is read: one local socket round trip, so a preview lags its
    /// panel by at most this.
    public static let refresh: TimeInterval = 5
    /// The daemon answers from memory; five seconds is a hang.
    public static let timeout: TimeInterval = 5

    public static func shown(latest: Result<WidgetReading, ReaderFault>?, lastGood: WidgetReading?,
                             now: Date = Date()) -> WidgetReading {
        switch latest {
        case let .success(reading):
            return reading
        case let .failure(fault):
            if let good = lastGood {
                let stale = good.widgets.map { stale($0, why: "the last good preview; the newest read failed: \(fault.why)") }
                return WidgetReading(owner: owner, taken: good.taken, widgets: stale)
            }
            return WidgetReading(owner: owner, taken: now.timeIntervalSince1970,
                                 widgets: [placeholder(fault.state, why: fault.why)])
        case nil:
            return WidgetReading(owner: owner, taken: now.timeIntervalSince1970,
                                 widgets: [placeholder(.loading, why: "reading the Divoom daemon's previews")])
        }
    }

    static func placeholder(_ state: WidgetReading.State, why: String) -> WidgetReading.Widget {
        WidgetReading.Widget(id: placeholderID, state: state, why: why, headline: "Divoom", tip: why)
    }

    static func stale(_ widget: WidgetReading.Widget, why: String) -> WidgetReading.Widget {
        restate(widget, state: .stale, why: why, keepImage: true)
    }

    static func restate(_ old: WidgetReading.Widget, state: WidgetReading.State, why: String,
                        keepImage: Bool) -> WidgetReading.Widget {
        WidgetReading.Widget(id: old.id, state: state, why: why, headline: old.headline, detail: old.detail,
                             tip: [old.tip, why].compactMap { $0 }.joined(separator: "\n"), rows: old.rows,
                             image: keepImage ? old.image : nil, ladders: old.ladders)
    }
}

/// What to do to the open panels for one reading.
public struct PanelPlan: Equatable, Sendable {
    public var create: [WidgetReading.Widget] = []
    public var update: [WidgetReading.Widget] = []
    public var close: [String] = []
}

public enum PanelSet {
    /// New ids open, listed ids update, and a panel the reading no longer lists stays, saying so (its
    /// docked place does not churn when a panel drops off for a moment). The no-panel placeholder is
    /// the one panel that closes: once a real panel is listed it has nothing left to say.
    public static func plan(open: [String], reading: WidgetReading) -> PanelPlan {
        var plan = PanelPlan()
        let listed = Set(reading.widgets.map(\.id))
        for widget in reading.widgets {
            if open.contains(widget.id) { plan.update.append(widget) } else { plan.create.append(widget) }
        }
        let realListed = listed.contains { $0 != PreviewFold.placeholderID }
        for id in open where !listed.contains(id) {
            if id == PreviewFold.placeholderID {
                if realListed { plan.close.append(id) }
                continue
            }
            let why = "the Divoom daemon no longer lists this panel; what it shows is unknown"
            plan.update.append(WidgetReading.Widget(id: id, state: .unavailable, why: why, headline: headline(of: id), tip: why))
        }
        return plan
    }

    /// Whether a widget rides the SpaceBar: the user's choice, except for the no-panel placeholder,
    /// which never docks (DV.WIDGETTERMINAL): it closes once a panel is listed, and a docked Loading
    /// tile would sit beside the real panels until then.
    public static func rides(_ id: String, chosen: Bool) -> Bool {
        chosen && id != PreviewFold.placeholderID
    }

    static func headline(of id: String) -> String {
        String(id.dropFirst(PreviewFold.placeholderID.count + 1))
    }
}

/// A preview's face is its picture (house UI rule 6: an icon cell carries only its picture). The kit's
/// value layout steps an image down out of a 56 pt cell (its fallbacks are the headline and the first
/// figure, never the image), so the app draws the picture itself inside the kit's `WidgetPanelFace`
/// and keeps the kit's own view for every placeholder and for Stale.
public enum PreviewPicture {
    /// The bytes of a PNG or GIF data URL, or nil for anything else.
    public static func bytes(_ dataURL: String) -> Data? {
        let prefixes = ["data:image/png;base64,", "data:image/gif;base64,"]
        guard let prefix = prefixes.first(where: dataURL.hasPrefix) else { return nil }
        return Data(base64Encoded: String(dataURL.dropFirst(prefix.count)))
    }

    /// Whether a widget is drawn as its picture: a fresh value that carries one.
    public static func drawsPicture(_ widget: WidgetReading.Widget) -> Bool {
        widget.state == .value && widget.image.flatMap { bytes($0.dataURL) } != nil
    }
}
