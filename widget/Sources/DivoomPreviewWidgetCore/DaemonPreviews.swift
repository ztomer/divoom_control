// DaemonPreviews.swift -- asking the running Divoom daemon what each panel shows, and the answer as a
// widget reading, one widget per panel.
//
// READ-ONLY: the one request is `screen_previews` (divoomd/src/screen_previews.rs), the daemon's record
// of the frames it streamed, where they were streamed. Nothing here writes to a panel, starts a daemon or
// changes a setting. The widget asks the socket itself rather than running `divoom-control`: the
// installed app carries no command-line reader, and a Python start every ten seconds is the costlier
// read. The mapping is the reader's (`divoom_lib/cli_preview.py` widget_reading), held to it by the
// parity fixture both suites read (Tests/Fixtures/preview_widget_parity.json).

import Darwin
import Foundation
import SpaceBarProtocol

/// What one ask of the daemon came to.
public enum DaemonRun: Equatable, Sendable {
    case unreachable(String)
    case timedOut(after: TimeInterval)
    case answered(Data)

    /// The ask's reading, or the fault that says why there is none.
    public func reading(taken: Double) -> Result<WidgetReading, ReaderFault> {
        switch self {
        case let .unreachable(why):
            let words = "no divoomd daemon is answering (\(why)); start the Divoom app, which owns the Bluetooth grant"
            return .failure(ReaderFault(state: .unavailable, why: words))
        case let .timedOut(after):
            return .failure(ReaderFault(state: .failed, why: "the Divoom daemon did not answer in \(Int(after)) s"))
        case let .answered(data):
            guard let reply = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                return .failure(ReaderFault(state: .failed, why: "the Divoom daemon sent not a reply"))
            }
            if reply["code"] as? String == "unknown_command" {
                let words = "the running divoomd predates screen_previews; update the Divoom app to read previews"
                return .failure(ReaderFault(state: .unavailable, why: words))
            }
            guard reply["success"] as? Bool == true else {
                let error = (reply["error"] as? String) ?? String(describing: reply)
                return .failure(ReaderFault(state: .failed, why: "the daemon refused screen_previews: \(error)"))
            }
            let reading = DaemonPreviews.reading(devices: reply["devices"] as? [[String: Any]] ?? [], taken: taken)
            if let refusal = reading.refusal {
                return .failure(ReaderFault(state: .failed, why: "the previews make no widget reading: \(refusal)"))
            }
            return .success(reading)
        }
    }
}

/// Why there is no fresh reading, as the placeholder state it is drawn in.
public struct ReaderFault: Error, Equatable, Sendable {
    public let state: WidgetReading.State
    public let why: String

    public init(state: WidgetReading.State, why: String) {
        self.state = state
        self.why = why
    }
}

public enum DaemonPreviews {
    static let failedStates: Set<String> = ["undecoded", "error"]

    /// The daemon's device entries as a reading: a streamed frame is a `value` whose image is those
    /// bytes; every other state a placeholder with the daemon's reason; no panel, one placeholder.
    public static func reading(devices: [[String: Any]], taken: Double) -> WidgetReading {
        var widgets: [WidgetReading.Widget] = []
        var seen: Set<String> = []
        for device in devices {
            let rawID = text(device["id"]) ?? "panel"
            let id = widgetID(rawID)
            guard seen.insert(id).inserted else { continue }
            let headline = text(device["name"]) ?? text(device["model"]) ?? rawID
            let state = text(device["state"]) ?? "unknown"
            if state == "frame", let frame = device["frame"] as? [String: Any], let url = text(frame["data_url"]) {
                widgets.append(WidgetReading.Widget(
                    id: id, state: .value, headline: headline,
                    tip: tip(device, rawID: rawID, why: nil),
                    image: WidgetReading.Image(dataURL: url, pixelated: true)))
            } else if state == "device_rendered", let channel = text(device["channel_name"]) {
                // DV.WIDGETCLOCK: a channel the panel draws itself is shown as that channel: the
                // daemon's drawing of it where it has one (the clock's time), else its name.
                let why = text(device["reason"]) ?? "the panel draws its \(channel) channel itself"
                let drawn = (device["rendering"] as? [String: Any]).flatMap { text($0["data_url"]) }
                widgets.append(WidgetReading.Widget(
                    id: id, state: .value, headline: drawn == nil ? channel : headline,
                    detail: drawn == nil ? "drawn by the panel" : nil,
                    tip: tip(device, rawID: rawID, why: why),
                    image: drawn.map { WidgetReading.Image(dataURL: $0, pixelated: true) }))
            } else {
                let why = text(device["reason"]) ?? "the panel's preview state is \(state)"
                widgets.append(WidgetReading.Widget(
                    id: id, state: failedStates.contains(state) ? .failed : .unavailable, why: why,
                    headline: headline, tip: tip(device, rawID: rawID, why: why)))
            }
        }
        if widgets.isEmpty {
            widgets.append(WidgetReading.Widget(id: PreviewFold.placeholderID, state: .unavailable,
                                                why: "no Divoom panel is registered or linked", headline: "Divoom"))
        }
        return WidgetReading(owner: PreviewFold.owner, taken: taken, widgets: widgets)
    }

    /// `com.divoom.control.preview.<panel id>`: keyed by the panel's stable id (a MAC or a UUID),
    /// lowercased, every run of other characters one dash.
    public static func widgetID(_ raw: String) -> String {
        var slug = ""
        var dash = false
        for scalar in raw.lowercased().unicodeScalars {
            if scalar.isASCII, CharacterSet.alphanumerics.contains(scalar) || scalar == "-" {
                slug.unicodeScalars.append(scalar)
                dash = false
            } else if !dash {
                slug.append("-")
                dash = true
            }
        }
        slug = slug.trimmingCharacters(in: CharacterSet(charactersIn: "-"))
        return "\(PreviewFold.placeholderID).\(slug.isEmpty ? "panel" : slug)"
    }

    static func tip(_ device: [String: Any], rawID: String, why: String?) -> String {
        let width = device["width"].flatMap { $0 is NSNull ? nil : number($0) }
        let size = width.flatMap { $0 == "0" ? nil : "\($0)x\(number(device["height"]))" }
        var parts: [String] = []
        for part in [text(device["name"]) ?? text(device["model"]) ?? rawID, text(device["model"]), size] {
            if let part, !parts.contains(part) { parts.append(part) }
        }
        let head = parts.joined(separator: ", ")
        if let why { return "\(head): \(why)" }
        let frame = device["frame"] as? [String: Any] ?? [:]
        let frames = (frame["frames"] as? Int).flatMap { $0 == 0 ? nil : $0 } ?? 1
        let age = (device["age_s"] as? Double).map { String(format: ", %.0f s ago", $0) } ?? ""
        return "\(head): \(frames) frame\(frames == 1 ? "" : "s") from \(text(device["source"]) ?? "None")\(age)"
    }

    static func text(_ value: Any?) -> String? {
        guard let string = value as? String, !string.isEmpty else { return nil }
        return string
    }

    static func number(_ value: Any?) -> String {
        if let int = value as? Int { return String(int) }
        if let double = value as? Double { return String(Int(double)) }
        return "None"
    }
}

/// The daemon's socket, asked once per read with a deadline: a hang is a failed read, never a frozen widget.
public enum DaemonSocket {
    /// The one request: read-only.
    public static let request = Data((#"{"command":"screen_previews","args":{}}"# + "\n").utf8)

    /// The GUI's daemon (divoom_client/daemon_protocol.py DEFAULT_SOCKET_PATH), unless `DIVOOM_SOCKET` names another.
    public static func path(environment: [String: String]) -> String {
        if let named = environment["DIVOOM_SOCKET"], !named.isEmpty { return named }
        return "/tmp/divoom.sock"
    }

    /// The largest reply read: four 64x64 animations as data URLs fit many times over.
    static let maxReply = 16 << 20

    /// Ask once, at most `timeout` seconds. Blocking: call it off the main thread.
    public static func ask(path: String, timeout: TimeInterval) -> DaemonRun {
        let sock = socket(AF_UNIX, SOCK_STREAM, 0)
        guard sock >= 0 else { return .unreachable("no socket: \(String(cString: strerror(errno)))") }
        defer { close(sock) }
        var limit = timeval(tv_sec: Int(timeout), tv_usec: Int32((timeout - floor(timeout)) * 1_000_000))
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
        var nosig: Int32 = 1
        setsockopt(sock, SOL_SOCKET, SO_NOSIGPIPE, &nosig, socklen_t(MemoryLayout<Int32>.size))
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let bytes = Array(path.utf8)
        guard bytes.count < MemoryLayout.size(ofValue: address.sun_path) else { return .unreachable("\(path): path too long") }
        withUnsafeMutableBytes(of: &address.sun_path) { raw in
            raw.copyBytes(from: bytes)
            raw[bytes.count] = 0
        }
        let connected = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(sock, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
        }
        guard connected == 0 else { return .unreachable("\(path): \(String(cString: strerror(errno)))") }
        let sent = request.withUnsafeBytes { send(sock, $0.baseAddress, request.count, 0) }
        guard sent == request.count else { return .unreachable("\(path): the request was not sent") }
        var reply = Data()
        var chunk = [UInt8](repeating: 0, count: 65536)
        let deadline = Date().addingTimeInterval(timeout)
        while reply.last != UInt8(ascii: "\n") {
            let got = recv(sock, &chunk, chunk.count, 0)
            if got > 0 {
                reply.append(contentsOf: chunk[0..<got])
                if reply.count > maxReply { return .answered(Data()) }
            } else if got == 0 {
                break
            } else if errno == EAGAIN || errno == EWOULDBLOCK || Date() >= deadline {
                return .timedOut(after: timeout)
            } else if errno != EINTR {
                return .unreachable("\(path): \(String(cString: strerror(errno)))")
            }
        }
        return .answered(reply)
    }
}
