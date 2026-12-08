// GifAnimation.swift -- a GIF preview played at the device's own frame timing (DV.WIDGETGIFFRAMES).
//
// The daemon records an animation it streamed as a looping GIF whose per-frame delays are the
// durations it sent the panel (divoomd/src/preview_url.rs -> media.rs encode_frames_to_gif). SpaceBarKit
// draws a widget image through SwiftUI's `Image(nsImage:)`, which shows a GIF's first frame only, so a
// panel that animates showed a still. The widget plays the GIF itself: each frame becomes its own PNG
// image, and the widget is re-drawn with the frame that is on screen at that moment. The timing is a
// pure function of the elapsed time, so the tests read it without a clock.

import Foundation
import ImageIO
import SpaceBarProtocol
import UniformTypeIdentifiers

public struct GifAnimation: Equatable, Sendable {
    public struct Frame: Equatable, Sendable {
        /// The frame alone, as a PNG data URL.
        public let dataURL: String
        /// How long the device shows it, in seconds.
        public let delay: TimeInterval
    }

    /// A GIF delay of 0 (or a few ms) means "as fast as you can" to the format; browsers draw it at
    /// 100 ms, and so does this, rather than spinning.
    static let fastest: TimeInterval = 0.02
    static let unstated: TimeInterval = 0.1

    public let frames: [Frame]

    /// One loop, in seconds.
    public var period: TimeInterval { frames.reduce(0) { $0 + $1.delay } }

    /// The GIF a data URL holds as frames, or nil when it is not a GIF of more than one frame: a PNG
    /// or a one-frame GIF is a still, drawn as it is.
    public init?(dataURL: String) {
        let prefix = "data:image/gif;base64,"
        guard dataURL.hasPrefix(prefix),
              let data = Data(base64Encoded: String(dataURL.dropFirst(prefix.count))),
              let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        let count = CGImageSourceGetCount(source)
        guard count > 1 else { return nil }
        var frames: [Frame] = []
        for index in 0..<count {
            guard let image = CGImageSourceCreateImageAtIndex(source, index, nil),
                  let png = Self.png(image) else { return nil }
            let delay = Self.delay(CGImageSourceCopyPropertiesAtIndex(source, index, nil) as? [CFString: Any])
            frames.append(Frame(dataURL: "data:image/png;base64," + png.base64EncodedString(), delay: delay))
        }
        self.frames = frames
    }

    /// The frame on screen `elapsed` seconds after the animation started; it loops forever.
    public func index(at elapsed: TimeInterval) -> Int {
        var into = max(0, elapsed).truncatingRemainder(dividingBy: period)
        for (index, frame) in frames.enumerated() {
            if into < frame.delay { return index }
            into -= frame.delay
        }
        return frames.count - 1
    }

    /// Seconds from `elapsed` until the frame on screen changes.
    public func untilNext(after elapsed: TimeInterval) -> TimeInterval {
        let start = max(0, elapsed)
        let loops = (start / period).rounded(.down)
        var end = loops * period
        for frame in frames {
            end += frame.delay
            if end > start { return end - start }
        }
        return frames[0].delay
    }

    /// `widget` drawing frame `index` in place of the whole GIF; every other field is the reading's.
    public func widget(_ widget: WidgetReading.Widget, frame index: Int) -> WidgetReading.Widget {
        let frame = frames[min(max(0, index), frames.count - 1)]
        return WidgetReading.Widget(
            id: widget.id, state: widget.state, why: widget.why, headline: widget.headline, detail: widget.detail,
            tip: widget.tip, rows: widget.rows, spark: widget.spark, sparkFloor: widget.sparkFloor,
            sparkTop: widget.sparkTop,
            image: WidgetReading.Image(dataURL: frame.dataURL, pixelated: widget.image?.pixelated),
            bars: widget.bars, graph: widget.graph, ladders: widget.ladders)
    }

    static func delay(_ properties: [CFString: Any]?) -> TimeInterval {
        let gif = properties?[kCGImagePropertyGIFDictionary] as? [CFString: Any]
        let stated = (gif?[kCGImagePropertyGIFUnclampedDelayTime] as? Double)
            ?? (gif?[kCGImagePropertyGIFDelayTime] as? Double)
        guard let stated, stated >= fastest else { return unstated }
        return stated
    }

    static func png(_ image: CGImage) -> Data? {
        let out = NSMutableData()
        guard let destination = CGImageDestinationCreateWithData(out, UTType.png.identifier as CFString, 1, nil)
        else { return nil }
        CGImageDestinationAddImage(destination, image, nil)
        guard CGImageDestinationFinalize(destination) else { return nil }
        return out as Data
    }
}
