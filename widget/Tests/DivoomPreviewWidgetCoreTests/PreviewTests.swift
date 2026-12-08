// PreviewTests.swift -- the widget's logic, pure: a reader run folded into the reading the panels draw,
// the panel set's bookkeeping, and where the reader is looked for.

import DivoomPreviewWidgetCore
import Foundation
import SpaceBarProtocol
import Testing

private let png = "data:image/png;base64,iVBORw0KGgo="

private func doc(_ widgets: [(String, String)]) -> WidgetReading {
    let items = widgets.map { id, state in
        let head = #""id":"com.divoom.control.preview.\#(id)","headline":"\#(id)","state":"\#(state)""#
        return state == "value"
            ? #"{\#(head),"image":{"data_url":"\#(png)","pixelated":true}}"#
            : #"{\#(head),"why":"the panel draws this itself"}"#
    }
    let data = Data(#"{"v":1,"owner":"com.divoom.control","taken":100,"widgets":[\#(items.joined(separator: ","))]}"#.utf8)
    guard case let .success(reading) = WidgetReading.read(data) else { fatalError("the test document is not a reading") }
    return reading
}

private struct Expectation {
    let run: DaemonRun
    let state: WidgetReading.State
    let words: String
}

@Suite struct DaemonRunTests {
    @Test func aGoodReplyIsItsReading() throws {
        let frame = #"{"data_url":"\#(png)","width":16,"height":16,"frames":1}"#
        let device = #"{"id":"AA:00","name":"Ditoo","state":"frame","frame":\#(frame)}"#
        let reply = Data(#"{"success":true,"now_ms":1,"devices":[\#(device)]}"#.utf8)
        let reading = try DaemonRun.answered(reply).reading(taken: 100).get()
        #expect(reading.widgets.map(\.id) == ["com.divoom.control.preview.aa-00"])
        #expect(reading.widgets[0].image?.dataURL == png)
        #expect(reading.widgets[0].image?.pixelated == true)
        #expect(reading.refusal == nil)
    }

    /// DV.WIDGETCLOCK: a channel the panel draws itself is never "No data": the clock is the
    /// daemon's drawing of the time, every other channel its name; an older daemon that names no
    /// channel keeps the honest placeholder.
    @Test func aPanelDrawnChannelIsShownAsThatChannel() throws {
        func widget(_ extra: String) throws -> WidgetReading.Widget {
            let device = #"{"id":"AA:00","name":"Ditoo","width":16,"height":16,"state":"device_rendered","#
                + #""reason":"the panel draws it","source":"switch_channel"\#(extra)}"#
            let reply = Data(#"{"success":true,"devices":[\#(device)]}"#.utf8)
            return try DaemonRun.answered(reply).reading(taken: 1).get().widgets[0]
        }
        let clock = try widget(#","channel":"clock","channel_name":"Clock","rendering":{"data_url":"\#(png)"}"#)
        #expect(clock.state == .value && clock.image?.dataURL == png && clock.headline == "Ditoo")
        #expect(PreviewPicture.drawsPicture(clock))
        let named = try widget(#","channel":"visualizer","channel_name":"Visualizer","rendering":null"#)
        #expect(named.state == .value && named.image == nil)
        #expect(named.headline == "Visualizer" && named.detail == "drawn by the panel")
        #expect(named.tip?.contains("Ditoo") == true)
        let old = try widget("")
        #expect(old.state == .unavailable && old.why == "the panel draws it")
    }

    @Test func everyFailureSaysWhyInWords() {
        let runs: [Expectation] = [
            Expectation(run: .unreachable("/tmp/x.sock: No such file"), state: .unavailable,
                        words: "no divoomd daemon is answering"),
            Expectation(run: .timedOut(after: 5), state: .failed, words: "did not answer in 5 s"),
            Expectation(run: .answered(Data("nope".utf8)), state: .failed, words: "not a reply"),
            Expectation(run: .answered(Data(#"{"success":false,"code":"unknown_command","error":"x"}"#.utf8)),
                        state: .unavailable, words: "predates screen_previews"),
            Expectation(run: .answered(Data(#"{"success":false,"error":"busy"}"#.utf8)), state: .failed,
                        words: "refused screen_previews: busy")
        ]
        for item in runs {
            guard case let .failure(fault) = item.run.reading(taken: 1) else {
                Issue.record("\(item.run) read as a reading")
                continue
            }
            #expect(fault.state == item.state, "\(item.run)")
            #expect(fault.why.contains(item.words), "\(fault.why)")
        }
    }

    /// The Python reader (`divoom-control preview --widget`) and this widget map the daemon's reply
    /// to the same reading: the fixture is the Python side's output, held by its own test.
    @Test func theMappingMatchesThePythonReader() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../Fixtures/preview_widget_parity.json")
        let fixture = try #require(try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        let taken = try #require(fixture["taken"] as? Double)
        let cases = try #require(fixture["cases"] as? [[String: Any]])
        #expect(cases.count == 3)
        for item in cases {
            let answer = try JSONSerialization.data(withJSONObject: try #require(item["answer"]))
            let expected = try WidgetReading.read(JSONSerialization.data(withJSONObject: try #require(item["reading"]))).get()
            let got = try DaemonRun.answered(answer).reading(taken: taken).get()
            #expect(got == expected, "\(item["name"] ?? "")")
        }
    }
}

@Suite struct FoldTests {
    @Test func beforeAnyGoodRunAFailureIsOnePlaceholderSayingWhy() {
        let shown = PreviewFold.shown(latest: .failure(ReaderFault(state: .unavailable, why: "no daemon")), lastGood: nil)
        #expect(shown.widgets.count == 1)
        #expect(shown.widgets[0].id == PreviewFold.placeholderID)
        #expect(shown.widgets[0].state == .unavailable)
        #expect(shown.widgets[0].why == "no daemon")
        #expect(shown.refusal == nil)
    }

    @Test func beforeTheFirstRunTheOnePlaceholderIsLoading() {
        let shown = PreviewFold.shown(latest: nil, lastGood: nil)
        #expect(shown.widgets.map(\.state) == [.loading])
        #expect(shown.refusal == nil)
    }

    @Test func aFailureAfterAGoodRunKeepsEveryPreviewAsStaleSayingWhy() throws {
        let good = doc([("a", "value"), ("b", "unavailable")])
        let shown = PreviewFold.shown(latest: .failure(ReaderFault(state: .failed, why: "timed out")), lastGood: good)
        #expect(shown.widgets.map(\.id) == good.widgets.map(\.id))
        #expect(shown.widgets.allSatisfy { $0.state == .stale })
        #expect(shown.widgets.allSatisfy { ($0.why ?? "").contains("timed out") })
        #expect(shown.widgets[0].image?.dataURL == png)
        #expect(shown.refusal == nil)
    }
}

@Suite struct PanelSetTests {
    private func reading(_ ids: [String]) throws -> WidgetReading {
        doc(ids.map { ($0, "value") })
    }

    @Test func newIdsOpenAndKnownIdsUpdate() throws {
        let plan = PanelSet.plan(open: ["com.divoom.control.preview.a"], reading: try reading(["a", "b"]))
        #expect(plan.create.map(\.id) == ["com.divoom.control.preview.b"])
        #expect(plan.update.map(\.id) == ["com.divoom.control.preview.a"])
        #expect(plan.close.isEmpty)
    }

    @Test func aPanelNoLongerListedStaysAsUnavailableSayingSo() throws {
        let plan = PanelSet.plan(open: ["com.divoom.control.preview.a", "com.divoom.control.preview.gone"],
                                 reading: try reading(["a"]))
        let gone = try #require(plan.update.first { $0.id == "com.divoom.control.preview.gone" })
        #expect(gone.state == .unavailable)
        #expect((gone.why ?? "").contains("no longer lists"))
        #expect(plan.close.isEmpty)
    }

    @Test func thePlaceholderClosesOnceARealPanelIsListed() throws {
        let plan = PanelSet.plan(open: [PreviewFold.placeholderID], reading: try reading(["a"]))
        #expect(plan.close == [PreviewFold.placeholderID])
        #expect(plan.create.map(\.id) == ["com.divoom.control.preview.a"])
    }
}

@Suite struct DaemonSocketTests {
    @Test func theSocketIsTheGUIsDaemonUnlessNamed() {
        #expect(DaemonSocket.path(environment: [:]) == "/tmp/divoom.sock")
        #expect(DaemonSocket.path(environment: ["DIVOOM_SOCKET": "/x.sock"]) == "/x.sock")
    }

    @Test func theWidgetAsksOnlyToRead() {
        #expect(DaemonSocket.request == Data((#"{"command":"screen_previews","args":{}}"# + "\n").utf8))
    }

    @Test func noDaemonIsUnreachableNotAHang() {
        guard case .unreachable = DaemonSocket.ask(path: "/nonexistent/divoom-widget-test.sock", timeout: 1) else {
            Issue.record("a missing socket did not read as unreachable"); return
        }
    }
}

@Suite struct PreviewPictureTests {
    @Test func aValueWithAPictureIsDrawnAsItsPicture() {
        let pictured = WidgetReading.Widget(id: "com.divoom.control.preview.a", state: .value, headline: "a",
                                            image: WidgetReading.Image(dataURL: png, pixelated: true))
        #expect(PreviewPicture.drawsPicture(pictured))
        #expect(PreviewPicture.bytes(png) == Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]))
    }

    @Test func placeholdersStaleAndBadURLsAreNot() {
        let stale = WidgetReading.Widget(id: "com.divoom.control.preview.a", state: .stale, why: "old", headline: "a",
                                         image: WidgetReading.Image(dataURL: png, pixelated: true))
        #expect(!PreviewPicture.drawsPicture(stale))
        let bad = WidgetReading.Widget(id: "com.divoom.control.preview.a", state: .value, headline: "a",
                                       image: WidgetReading.Image(dataURL: "data:image/jpeg;base64,AAAA"))
        #expect(!PreviewPicture.drawsPicture(bad))
        #expect(PreviewPicture.bytes("data:image/png;base64,!!!") == nil)
    }
}
