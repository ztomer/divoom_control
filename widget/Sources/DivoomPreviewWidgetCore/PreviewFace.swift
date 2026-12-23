// PreviewFace.swift -- what one preview's panel shows. SpaceBarKit draws all of it; this only chooses
// what the kit is given (DC.SBKREPIN).
//
// A fresh preview is its picture (house UI rule 6: an icon cell carries only its picture). The kit
// draws a value's headline under its picture, which leaves the picture 18 pt of a 56 pt cell, so a
// fresh picture is handed over without its words and takes the cell's whole 40 pt. The words are not
// lost: they are the panel's hover and its accessibility label. A Stale preview and a placeholder are
// handed over whole: the kit keeps the picture over its age, and the reason there is none.

import Foundation
import ImageIO
import SpaceBarKit
import SpaceBarProtocol
import SwiftUI

public struct PreviewFace: View {
    let widget: WidgetReading.Widget
    let taken: Date
    let now: Date
    let frame: PanelFrameStyle

    public init(widget: WidgetReading.Widget, taken: Date, now: Date = Date(), frame: PanelFrameStyle) {
        self.widget = widget
        self.taken = taken
        self.now = now
        self.frame = frame
    }

    public var body: some View {
        if let picture = Self.pictureOnly(widget) {
            WidgetPanelView(widget: picture, taken: taken, now: now, frame: frame)
                .accessibilityElement(children: .ignore)
                .accessibilityAddTraits(.isImage)
                .accessibilityLabel(picture.tip ?? "")
        } else {
            WidgetPanelView(widget: widget, taken: taken, now: now, frame: frame)
        }
    }

    /// A fresh reading's picture with no words beside it, its hover what it was (the headline when the
    /// reading has none). Nil for every other state, and for an image that is not a picture: the kit
    /// would draw an empty panel, so that one keeps its words.
    static func pictureOnly(_ widget: WidgetReading.Widget) -> WidgetReading.Widget? {
        guard widget.state == .value, let image = widget.image, isPicture(image.dataURL) else { return nil }
        return WidgetReading.Widget(id: widget.id, state: .value, headline: "", tip: widget.tip ?? widget.headline, image: image)
    }

    private static func isPicture(_ dataURL: String) -> Bool {
        guard let comma = dataURL.firstIndex(of: ","),
              let data = Data(base64Encoded: String(dataURL[dataURL.index(after: comma)...])),
              let source = CGImageSourceCreateWithData(data as CFData, nil) else { return false }
        return CGImageSourceCreateImageAtIndex(source, 0, nil) != nil
    }
}
