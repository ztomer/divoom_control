// GifAnimationTests.swift -- a GIF preview plays every frame at the delays the daemon wrote
// (DV.WIDGETGIFFRAMES), read as a pure function of elapsed time.

import CoreGraphics
import DivoomPreviewWidgetCore
import Foundation
import ImageIO
import SpaceBarProtocol
import Testing
import UniformTypeIdentifiers

/// A 2x2 solid image of one colour.
private func solid(_ red: UInt8, _ green: UInt8, _ blue: UInt8) -> CGImage {
    let pixels: [UInt8] = Array(repeating: [red, green, blue, 255], count: 4).flatMap { $0 }
    let provider = CGDataProvider(data: Data(pixels) as CFData)!
    return CGImage(width: 2, height: 2, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: 8,
                   space: CGColorSpaceCreateDeviceRGB(),
                   bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                   provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent)!
}

/// A looping GIF of `frames`, each `(image, delay seconds)`, as a data URL.
private func gif(_ frames: [(CGImage, Double)]) -> String {
    let out = NSMutableData()
    let destination = CGImageDestinationCreateWithData(out, UTType.gif.identifier as CFString, frames.count, nil)!
    CGImageDestinationSetProperties(destination, [
        kCGImagePropertyGIFDictionary: [kCGImagePropertyGIFLoopCount: 0]
    ] as CFDictionary)
    for (image, delay) in frames {
        CGImageDestinationAddImage(destination, image, [
            kCGImagePropertyGIFDictionary: [kCGImagePropertyGIFDelayTime: delay]
        ] as CFDictionary)
    }
    #expect(CGImageDestinationFinalize(destination))
    return "data:image/gif;base64," + (out as Data).base64EncodedString()
}

/// The first pixel's red, green and blue in a PNG data URL.
private func colour(_ dataURL: String) -> [UInt8] {
    let data = Data(base64Encoded: String(dataURL.dropFirst("data:image/png;base64,".count)))!
    let image = CGImageSourceCreateImageAtIndex(CGImageSourceCreateWithData(data as CFData, nil)!, 0, nil)!
    var pixel = [UInt8](repeating: 0, count: 4)
    let context = CGContext(data: &pixel, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4,
                            space: CGColorSpaceCreateDeviceRGB(),
                            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    context.draw(image, in: CGRect(x: 0, y: 0, width: 1, height: 1))
    return Array(pixel[0..<3])
}

private let rgb = gif([(solid(255, 0, 0), 0.1), (solid(0, 255, 0), 0.2), (solid(0, 0, 255), 0.3)])

@Suite struct GifAnimationTests {
    @Test func everyFrameIsItsOwnPictureAtItsOwnDelay() throws {
        let animation = try #require(GifAnimation(dataURL: rgb))
        #expect(animation.frames.map(\.delay) == [0.1, 0.2, 0.3])
        #expect(animation.frames.map { colour($0.dataURL) } == [[255, 0, 0], [0, 255, 0], [0, 0, 255]])
        #expect(abs(animation.period - 0.6) < 1e-9)
    }

    @Test func theFrameOnScreenFollowsTheDelaysAndLoops() throws {
        let animation = try #require(GifAnimation(dataURL: rgb))
        let moments = [0.0, 0.05, 0.11, 0.25, 0.31, 0.59, 0.61, 0.75, 1.0, 6.05]
        #expect(moments.map(animation.index(at:)) == [0, 0, 1, 1, 2, 2, 0, 1, 2, 0])
        #expect(abs(animation.untilNext(after: 0) - 0.1) < 1e-9)
        #expect(abs(animation.untilNext(after: 0.15) - 0.15) < 1e-9)
        #expect(abs(animation.untilNext(after: 0.65) - 0.05) < 1e-9)
    }

    @Test func aStillIsNotAnimated() {
        #expect(GifAnimation(dataURL: gif([(solid(9, 9, 9), 0.5)])) == nil)
        #expect(GifAnimation(dataURL: "data:image/png;base64,iVBORw0KGgo=") == nil)
        #expect(GifAnimation(dataURL: "data:image/gif;base64,not-base64!") == nil)
    }

    @Test func anUnstatedDelayIsATenthOfASecond() throws {
        let animation = try #require(GifAnimation(dataURL: gif([(solid(255, 0, 0), 0), (solid(0, 0, 255), 0.25)])))
        #expect(animation.frames.map(\.delay) == [0.1, 0.25])
    }

    @Test func theWidgetDrawsTheFrameAndKeepsTheReading() throws {
        let animation = try #require(GifAnimation(dataURL: rgb))
        let reading = WidgetReading.Widget(
            id: "com.divoom.control.preview.a", state: .value, headline: "Ditoo", tip: "Ditoo, 16x16",
            image: WidgetReading.Image(dataURL: rgb, pixelated: true))
        let shown = animation.widget(reading, frame: 2)
        #expect(shown.image == WidgetReading.Image(dataURL: animation.frames[2].dataURL, pixelated: true))
        #expect(shown.id == reading.id && shown.headline == reading.headline && shown.tip == reading.tip)
        #expect(shown.state == .value)
    }
}
