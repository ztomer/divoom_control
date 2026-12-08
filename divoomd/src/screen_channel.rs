//! Which channel a panel-drawn screen is on, and the one channel the daemon
//! can draw honestly itself: the clock (DV.WIDGETCLOCK).
//!
//! Owner 2026-12-08: with the panel on its clock the preview widget showed
//! "No data". A channel the panel draws itself leaves the daemon no pixels
//! (`Shown::DeviceRendered`), but the write that selected it names the
//! channel, so the preview can say which one it is instead of a generic
//! absence (house rule #12). For the clock the daemon also draws the time,
//! in the panel's own bitmap font at the panel's size (`render_text`, the
//! renderer the panel's text frames come from): the panel's clock face is a
//! firmware design the daemon holds no pixels for, so the drawing is marked
//! `approximate` and says so, never passed off as the panel's frame.

use serde_json::{json, Value};

use crate::image_proc::Frame;
use crate::packets::Channel;
use crate::protocol::Request;

/// Every channel a write can leave on a panel: `(id, name)`. The ids are
/// `switch_channel`'s canonical names; `text` is the scrolling-text screen.
pub const CHANNELS: &[(&str, &str)] = &[
    ("clock", "Clock"),
    ("lighting", "Ambient light"),
    ("cloud", "Cloud channel"),
    ("vj", "VJ effects"),
    ("visualizer", "Visualizer"),
    ("design", "Design"),
    ("scoreboard", "Scoreboard"),
    ("text", "Scrolling text"),
];

/// A channel id's display name.
#[must_use]
pub fn name(id: &str) -> Option<&'static str> {
    CHANNELS.iter().find(|(i, _)| *i == id).map(|(_, n)| *n)
}

const fn id_of(channel: Channel) -> &'static str {
    match channel {
        Channel::Clock => "clock",
        Channel::Lighting => "lighting",
        Channel::Cloud => "cloud",
        Channel::Vj => "vj",
        Channel::Visualization => "visualizer",
        Channel::Design => "design",
        Channel::Scoreboard => "scoreboard",
    }
}

/// The channel a successful repaint by `method` left on the panel.
#[must_use]
pub fn of_call(method: &str, req: &Request) -> Option<&'static str> {
    Some(match method {
        "show_clock" | "set_clock" | "set_clock_rich" => "clock",
        "show_light" | "set_light" => "lighting",
        "show_text" => "text",
        "set_design" | "show_design" => "design",
        "show_effects" => "vj",
        "show_visualization" => "visualizer",
        "show_scoreboard" => "scoreboard",
        "show_hot_channel" => "cloud",
        "switch_channel" => {
            let channel = req
                .args
                .get("args")
                .and_then(|a| a.get(0))
                .and_then(Value::as_str)
                .or_else(|| {
                    req.args
                        .get("kwargs")
                        .and_then(|k| k.get("channel"))
                        .and_then(Value::as_str)
                })
                .or_else(|| req.args.get("channel").and_then(Value::as_str))?;
            id_of(Channel::from_name(channel)?)
        }
        _ => return None,
    })
}

/// The channel an out-of-band writer leaves (`mark_device_rendered`'s source).
#[must_use]
pub fn of_source(source: &str) -> Option<&'static str> {
    match source {
        "gallery_store" | "custom_art_push" => Some("design"),
        "hot_update" => Some("cloud"),
        _ => None,
    }
}

/// The daemon's own drawing of `channel` at `width` x `height`, now: the
/// clock's time as `HH:MM` (local), else nothing. `None` for every channel
/// the daemon cannot draw honestly.
#[must_use]
pub fn rendering(channel: &str, width: i32, height: i32) -> Option<Value> {
    if channel != "clock" {
        return None;
    }
    let now = jiff::ZonedDateTime::now();
    let time = now.strftime("%H:%M").to_string();
    let edge = width.min(height).clamp(16, 64);
    let rgb = clock_face(
        &now.strftime("%H").to_string(),
        &now.strftime("%M").to_string(),
        edge,
    )?;
    let frame: Frame = (rgb, edge, edge, 0);
    let data_url = crate::preview_url::data_url(&[frame])?;
    Some(json!({
        "of": channel,
        "data_url": data_url,
        "mime": "image/png",
        "width": edge,
        "height": edge,
        "frames": 1,
        "time": time,
        "approximate": true,
        "what": "the time as the daemon draws it in the panel's font; the panel's own clock \
                 face is a firmware design the daemon holds no pixels for",
    }))
}

/// 3x5 digits, one row of three bits per line, top first: the digit shape a
/// 16 px Divoom clock face draws (the font blob's half-size glyphs read as
/// `]-|` for `14` at that scale).
const DIGITS: [[u8; 5]; 10] = [
    [0b111, 0b101, 0b101, 0b101, 0b111],
    [0b010, 0b110, 0b010, 0b010, 0b111],
    [0b111, 0b001, 0b111, 0b100, 0b111],
    [0b111, 0b001, 0b111, 0b001, 0b111],
    [0b101, 0b101, 0b111, 0b001, 0b001],
    [0b111, 0b100, 0b111, 0b001, 0b111],
    [0b111, 0b100, 0b111, 0b101, 0b111],
    [0b111, 0b001, 0b001, 0b001, 0b001],
    [0b111, 0b101, 0b111, 0b101, 0b111],
    [0b111, 0b101, 0b111, 0b001, 0b111],
];

/// `HH:MM` on a square panel of `edge` pixels. A 16 px panel has no room for
/// five glyphs on one line, so it takes hours over minutes in 3x5 digits;
/// 32 px takes the line in the full font; larger panels the 32 px face
/// scaled up pixel for pixel.
fn clock_face(hours: &str, minutes: &str, edge: i32) -> Option<Vec<u8>> {
    use crate::live_jobs::render::render_text;
    let side = usize::try_from(edge).ok()?;
    if edge < 32 {
        let mut buf = vec![0u8; side * side * 3];
        let top = side / 2 - 6;
        for (row, text) in [hours, minutes].into_iter().enumerate() {
            let digits: Vec<usize> = text
                .bytes()
                .map(|c| usize::from(c.wrapping_sub(b'0')))
                .collect();
            let width = digits.len() * 4 - 1;
            let x0 = side.saturating_sub(width) / 2;
            let y0 = top + row * 7;
            for (i, d) in digits.into_iter().enumerate() {
                for (dy, bits) in DIGITS.get(d)?.iter().enumerate() {
                    for dx in 0..3 {
                        if bits & (0b100 >> dx) != 0 {
                            let at = ((y0 + dy) * side + x0 + i * 4 + dx) * 3;
                            buf.get_mut(at..at + 3)?.copy_from_slice(&[255, 255, 255]);
                        }
                    }
                }
            }
        }
        return Some(buf);
    }
    let base = render_text(&format!("{hours}:{minutes}"), (255, 255, 255), 32, true);
    if edge == 32 {
        return Some(base);
    }
    let scale = usize::try_from(edge / 32).ok()?.max(1);
    let mut buf = vec![0u8; side * side * 3];
    for y in 0..32 * scale {
        for x in 0..32 * scale {
            let from = ((y / scale) * 32 + x / scale) * 3;
            let to = (y * side + x) * 3;
            buf[to..to + 3].copy_from_slice(&base[from..from + 3]);
        }
    }
    Some(buf)
}
