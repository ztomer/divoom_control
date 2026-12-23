// PictureCellRenderTests.swift -- a panel's picture is drawn by SpaceBarKit alone, pixel for pixel, in the
// one widget size's 56 pt cell (DC.SBKREPIN). The kit used to step a picture out of that cell, so the
// app drew it itself; the pinned release keeps it.
//
// The instrument draws the view at 2x with no window and reads the picture back: its colours are two
// the kit never inks, so what is found is the picture, and a smoothed edge is a third colour. It draws
// with ImageRenderer, which honours a layer's nearest-neighbour filter as the screen does; the view's
// own cacheDisplay smooths every picture. DIVOOM_WIDGET_RENDERS=<dir> writes every face as a PNG, in
// light and dark, through cacheDisplay all the same: ImageRenderer cannot draw the panel's glass.

import AppKit
@testable import DivoomPreviewWidgetCore
import SpaceBarKit
import SpaceBarProtocol
import SwiftUI
import Testing

/// A square test picture: a checker of pure red and pure blue, one source pixel a square, with the
/// top-left quarter all red, so a flipped or shifted drawing is seen too.
private struct Checker {
    let side: Int

    func isRed(_ column: Int, _ row: Int) -> Bool {
        (column < side / 2 && row < side / 2) || (column + row).isMultiple(of: 2)
    }

    func dataURL() throws -> String {
        let rep = try #require(NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side, bitsPerSample: 8, samplesPerPixel: 4,
            hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
        let bytes = try #require(rep.bitmapData)
        for row in 0 ..< side {
            for column in 0 ..< side {
                let base = row * rep.bytesPerRow + column * 4
                let red = isRed(column, row)
                (bytes[base], bytes[base + 1], bytes[base + 2], bytes[base + 3]) = (red ? 255 : 0, 0, red ? 0 : 255, 255)
            }
        }
        return "data:image/png;base64," + (try #require(rep.representation(using: .png, properties: [:]))).base64EncodedString()
    }
}

/// What a render shows of the picture.
private struct Seen {
    enum Ink { case red, blue, other }

    /// The box, in render pixels, that holds every pixel of the picture's two colours.
    var box = CGRect.null
    /// Pixels inside the box that are neither colour: what smoothing makes of an edge.
    var blended = 0
    /// Source pixels whose place in the box is not their colour.
    var wrong = 0

    init(_ rep: NSBitmapImageRep, of picture: Checker) {
        let inks = (0 ..< rep.pixelsHigh).map { row in (0 ..< rep.pixelsWide).map { Self.ink(rep.colorAt(x: $0, y: row)) } }
        for (row, line) in inks.enumerated() {
            for (column, ink) in line.enumerated() where ink != .other {
                box = box.union(CGRect(x: column, y: row, width: 1, height: 1))
            }
        }
        guard !box.isNull else { return }
        for row in Int(box.minY) ..< Int(box.maxY) {
            blended += inks[row][Int(box.minX) ..< Int(box.maxX)].count { $0 == .other }
        }
        let step = box.width / CGFloat(picture.side)
        for row in 0 ..< picture.side {
            for column in 0 ..< picture.side {
                let across = Int(box.minX + (CGFloat(column) + 0.5) * step)
                let down = Int(box.minY + (CGFloat(row) + 0.5) * step)
                if inks[down][across] != (picture.isRed(column, row) ? .red : .blue) { wrong += 1 }
            }
        }
    }

    private static func ink(_ color: NSColor?) -> Ink {
        guard let color = color?.usingColorSpace(.sRGB), color.alphaComponent > 0.95,
              color.greenComponent < 0.3 else { return .other }
        if color.redComponent > 0.85, color.blueComponent < 0.2 { return .red }
        if color.blueComponent > 0.85, color.redComponent < 0.2 { return .blue }
        return .other
    }
}

@Suite @MainActor struct PictureCellRenderTests {
    private static let scale = 2

    private static func reading(_ image: WidgetReading.Image?, state: WidgetReading.State = .value,
                                headline: String = "Ditoo-Pro") -> WidgetReading.Widget {
        WidgetReading.Widget(id: "com.divoom.control.preview.a", state: state, why: state == .value ? nil : "the read failed",
                             headline: headline, tip: "Ditoo-Pro, 16x16", image: image)
    }

    private static let taken = Date(timeIntervalSince1970: 0)

    /// `view` in a square cell, its picture's edges as the screen draws them.
    private static func drawn(_ view: some View, cell: CGFloat, dark: Bool = false) throws -> NSBitmapImageRep {
        let renderer = ImageRenderer(content: view.frame(width: cell, height: cell)
            .environment(\.colorScheme, dark ? .dark : .light))
        renderer.scale = CGFloat(scale)
        return NSBitmapImageRep(cgImage: try #require(renderer.cgImage))
    }

    /// `view` in a square cell with the panel's own frame, for the eye.
    private static func shown(_ view: some View, cell: Int, dark: Bool) throws -> NSBitmapImageRep {
        let host = NSHostingView(rootView: view)
        host.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        host.frame = NSRect(x: 0, y: 0, width: cell, height: cell)
        host.layoutSubtreeIfNeeded()
        let rep = try #require(NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: cell * scale, pixelsHigh: cell * scale, bitsPerSample: 8, samplesPerPixel: 4,
            hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
        rep.size = host.frame.size
        host.cacheDisplay(in: host.bounds, to: rep)
        return rep
    }

    private static func kit(_ widget: WidgetReading.Widget) -> WidgetPanelView {
        WidgetPanelView(widget: widget, taken: taken, now: taken + 300, frame: .default)
    }

    @Test(arguments: [false, true])
    func theKitDrawsAPictureBesideItsWordsInThe56PointCell(dark: Bool) throws {
        let picture = Checker(side: 16)
        let image = WidgetReading.Image(dataURL: try picture.dataURL(), pixelated: true)
        let seen = Seen(try Self.drawn(Self.kit(Self.reading(image)), cell: 56, dark: dark), of: picture)
        #expect(seen.box.width >= 16 && seen.box.width == seen.box.height, "the picture's box is \(seen.box)")
        #expect(seen.blended == 0 && seen.wrong == 0, "\(seen.blended) blended pixels, \(seen.wrong) misplaced")
    }

    /// What ships: the picture alone, filling the cell inside the frame's inset, whatever its size.
    @Test(arguments: [16, 32, 64], PanelFrameStyle.allCases)
    func aFreshPreviewIsItsPictureAcrossTheCell(side: Int, frame: PanelFrameStyle) throws {
        let picture = Checker(side: side)
        let image = WidgetReading.Image(dataURL: try picture.dataURL(), pixelated: true)
        let face = PreviewFace(widget: Self.reading(image), taken: Self.taken, now: Self.taken + 300, frame: frame)
        let seen = Seen(try Self.drawn(face, cell: 56), of: picture)
        let across = (56 - 2 * frame.contentInset) * CGFloat(Self.scale)
        #expect(seen.box.size == CGSize(width: across, height: across), "the picture's box is \(seen.box)")
        #expect(seen.blended == 0 && seen.wrong == 0, "\(seen.blended) blended pixels, \(seen.wrong) misplaced")
    }

    /// The instrument, on the same picture smoothed: it must see the blends.
    @Test func aSmoothedPictureIsSeen() throws {
        let picture = Checker(side: 16)
        let image = WidgetReading.Image(dataURL: try picture.dataURL(), pixelated: false)
        let seen = Seen(try Self.drawn(Self.kit(Self.reading(image, headline: "")), cell: 56), of: picture)
        #expect(!seen.box.isNull && seen.blended > 0, "\(seen.blended) blended pixels in \(seen.box)")
    }

    @Test func onlyAFreshPictureDropsItsWordsAndTheHoverKeepsThem() throws {
        let image = WidgetReading.Image(dataURL: try Checker(side: 16).dataURL(), pixelated: true)
        let alone = try #require(PreviewFace.pictureOnly(Self.reading(image)))
        #expect(alone.headline.isEmpty && alone.detail == nil && alone.image == image && alone.tip == "Ditoo-Pro, 16x16")
        let untipped = WidgetReading.Widget(id: "a", state: .value, headline: "Ditoo-Pro", image: image)
        #expect(PreviewFace.pictureOnly(untipped)?.tip == "Ditoo-Pro")

        #expect(PreviewFace.pictureOnly(Self.reading(image, state: .stale)) == nil)
        #expect(PreviewFace.pictureOnly(Self.reading(nil)) == nil)
        for bad in ["data:image/png;base64,iVBORw0KGgo=", "data:image/png;base64,!!!", "no comma"] {
            #expect(PreviewFace.pictureOnly(Self.reading(WidgetReading.Image(dataURL: bad))) == nil, "\(bad)")
        }
    }

    private nonisolated static let renders = ProcessInfo.processInfo.environment["DIVOOM_WIDGET_RENDERS"]
        .map { URL(fileURLWithPath: $0) }

    @Test(.enabled(if: renders != nil, "DIVOOM_WIDGET_RENDERS names no directory"))
    func rendersForTheEye() throws {
        let out = try #require(Self.renders)
        let image = WidgetReading.Image(dataURL: try Checker(side: 16).dataURL(), pixelated: true)
        let big = WidgetReading.Image(dataURL: try Checker(side: 64).dataURL(), pixelated: true)
        let none = WidgetReading.Widget(id: "com.divoom.control.preview", state: .unavailable,
                                        why: "no Divoom panel is registered or linked", headline: "Divoom")
        let faces: [(String, WidgetReading.Widget)] = [
            ("fresh16", Self.reading(image)), ("fresh64", Self.reading(big)), ("stale16", Self.reading(image, state: .stale)),
            ("stale64", Self.reading(big, state: .stale)), ("nopanel", none)
        ]
        for (name, widget) in faces {
            for frame in PanelFrameStyle.allCases {
                for cell in [56, 96] {
                    for dark in [false, true] {
                        let face = PreviewFace(widget: widget, taken: Self.taken, now: Self.taken + 300, frame: frame)
                        let name = "\(name)-\(frame.rawValue)-\(cell)-\(dark ? "dark" : "light").png"
                        let rep = try Self.shown(face, cell: cell, dark: dark)
                        try #require(rep.representation(using: .png, properties: [:])).write(to: out.appendingPathComponent(name))
                    }
                }
            }
        }
    }
}
