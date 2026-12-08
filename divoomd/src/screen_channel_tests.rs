//! DV.WIDGETCLOCK, inside the crate: the channel of every out-of-band writer,
//! the clock face at every panel size, and the reason a panel-drawn screen
//! gives when no channel is named.

use std::sync::Arc;

use serde_json::{json, Value};

use crate::daemon::Daemon;
use crate::device::screen::{Screen, Shown};
use crate::protocol::make_request;
use crate::screen_channel::{name, of_call, of_source, rendering, CHANNELS};
use crate::socket_server::Handler;

fn call(method: &str, args: &Value) -> crate::protocol::Request {
    make_request(
        "device_call",
        Some(json!({ "mac": "M", "method": method, "args": args })),
        None,
    )
}

#[test]
fn every_named_repaint_names_its_channel_and_every_id_its_name() {
    for (method, id) in [
        ("show_clock", "clock"),
        ("set_light", "lighting"),
        ("show_text", "text"),
        ("show_design", "design"),
        ("show_effects", "vj"),
        ("show_visualization", "visualizer"),
        ("show_scoreboard", "scoreboard"),
        ("show_hot_channel", "cloud"),
    ] {
        assert_eq!(
            of_call(method, &call(method, &json!([]))),
            Some(id),
            "{method}"
        );
    }
    assert_eq!(
        of_call("switch_channel", &call("switch_channel", &json!(["nope"]))),
        None
    );
    assert_eq!(
        of_call("set_brightness", &call("set_brightness", &json!([50]))),
        None
    );
    for (id, n) in CHANNELS {
        assert_eq!(name(id), Some(*n));
    }
    assert_eq!(name("nope"), None);
}

#[test]
fn every_out_of_band_writer_names_its_channel() {
    assert_eq!(of_source("gallery_store"), Some("design"));
    assert_eq!(of_source("custom_art_push"), Some("design"));
    assert_eq!(of_source("hot_update"), Some("cloud"));
    assert_eq!(of_source("something_else"), None);
}

/// Lit pixels of an `edge`-square RGB drawing of the clock.
fn lit(edge: i32) -> usize {
    use base64::Engine as _;
    let r = rendering("clock", edge, edge).expect("the clock is drawn");
    assert_eq!(r["width"], json!(edge));
    let url = r["data_url"].as_str().expect("data_url");
    let png = base64::engine::general_purpose::STANDARD
        .decode(url.trim_start_matches("data:image/png;base64,"))
        .expect("base64");
    let img = image::load_from_memory(&png).expect("png").to_rgb8();
    assert_eq!(img.width(), u32::try_from(edge).expect("edge"));
    img.pixels().filter(|p| p.0 != [0, 0, 0]).count()
}

#[test]
fn the_clock_is_drawn_at_every_panel_size_and_nothing_else_is() {
    let (small, mid, big) = (lit(16), lit(32), lit(64));
    assert!(small > 10 && mid > 10, "{small} {mid}");
    assert_eq!(
        big,
        mid * 4,
        "64 px is the 32 px face doubled pixel for pixel"
    );
    assert!(rendering("visualizer", 16, 16).is_none());
}

#[test]
fn a_panel_drawn_screen_with_no_channel_says_so_without_one() {
    let s = Screen::new("show_text", Shown::DeviceRendered);
    let (state, why) = crate::screen_previews::state_of(true, Some(&s));
    assert_eq!(state, "device_rendered");
    assert!(why
        .expect("why")
        .starts_with("the panel draws this itself (show_text)"));
}

#[tokio::test]
async fn an_out_of_band_write_is_recorded_on_its_channel() {
    let d = Arc::new(Daemon::new());
    d.initialize_self_weak(Arc::downgrade(&d));
    let reply = d
        .handle(make_request(
            "connect",
            Some(json!({ "mock": true, "mac": "OOB", "name": "Ditoo" })),
            None,
        ))
        .await;
    assert_eq!(reply["success"], json!(true), "{reply}");
    let device = d.fleet.get("OOB").await.expect("the mock panel");
    crate::screen_previews::mark_device_rendered(&device, "hot_update");
    let screen = device.screen().expect("a record");
    assert_eq!(
        (screen.shown, screen.channel),
        (Shown::DeviceRendered, Some("cloud"))
    );
}
