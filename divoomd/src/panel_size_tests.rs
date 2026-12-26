//! DV.PANELREGISTRY: a panel's size comes from the record of its model, and a
//! size nobody knows stays unknown. No radio, no cloud.
//!
//! The size used to be read from the name the live link had: a Pixoo64 the
//! owner renamed "Kitchen" was drawn and sent art at 16, and so was a panel
//! whose name matched no model.

use crate::daemon::{Daemon, DeviceTransport};
use crate::outside::Server;
use crate::outside_tests::FakeServer;
use crate::protocol::make_request;
use crate::socket_server::Handler;
use base64::Engine;
use serde_json::{json, Value};
use std::sync::Arc;

const PANEL: &str = "C0:FF:EE:00:00:01";

async fn ask(d: &Daemon, command: &str, args: Value) -> Value {
    d.handle(make_request(command, Some(args), None)).await
}

async fn transport(d: &Daemon) -> Arc<DeviceTransport> {
    let panel = d.fleet.get(PANEL).await.expect("in the fleet");
    panel.transport().await.expect("linked")
}

/// A practice panel that was linked as `name`.
async fn linked_as(name: &str) -> Arc<Daemon> {
    let d = Arc::new(Daemon::new());
    d.initialize_self_weak(Arc::downgrade(&d));
    let args = json!({"mock": true, "mac": PANEL, "name": name});
    let reply = ask(&d, "connect", args).await;
    assert_eq!(reply["success"], json!(true), "{reply}");
    d
}

/// The same, and the owner has renamed it since.
async fn renamed(name: &str) -> Arc<Daemon> {
    let d = linked_as(name).await;
    transport(&d)
        .await
        .set_cached_device_name("Kitchen".to_string());
    d
}

/// The panel over a Bluetooth serial link, which takes a page of custom art.
#[cfg(feature = "ble")]
async fn over_serial(name: &str) -> Arc<Daemon> {
    let d = renamed(name).await;
    let link = crate::spp::tests::linked_as("Kitchen").await;
    let link = Arc::new(DeviceTransport::Spp(link));
    d.fleet.adopt(PANEL, link).await;
    d
}

async fn sent(d: &Daemon) -> Value {
    ask(d, "mock_sent", json!({"mac": PANEL})).await["sent"].clone()
}

fn asks_for_the_model(reply: &Value) {
    assert_eq!(reply["success"], json!(false), "{reply}");
    assert_eq!(reply["code"], json!("unsupported"), "{reply}");
    let why = reply["error"].as_str().unwrap_or_default();
    assert!(why.contains("Which model is it?"), "{why}");
}

async fn show_art(d: &Daemon, edge: u32) -> Value {
    let img = image::RgbImage::from_pixel(edge, edge, image::Rgb([255, 0, 0]));
    let mut png = std::io::Cursor::new(Vec::new());
    image::DynamicImage::ImageRgb8(img)
        .write_to(&mut png, image::ImageFormat::Png)
        .expect("a png");
    let png = base64::engine::general_purpose::STANDARD.encode(png.into_inner());
    let call = json!({"method": "display.show_image", "args": [], "mac": PANEL,
                      "kwargs": {"art": "pixel"}, "blobs": {"0": png}});
    ask(d, "device_call", call).await
}

#[tokio::test]
async fn a_renamed_panel_keeps_the_size_of_its_model() {
    for (name, bit, edge) in [("Ditoo-light", 1, 16), ("Pixoo64-light", 4, 64)] {
        let d = renamed(name).await;
        let gallery = crate::cloud_cmds::gallery_size(&d, &json!({"mac": PANEL})).await;
        assert_eq!(gallery, Ok((bit, Some(edge))), "{name}");
        let (lease, monthly) = crate::monthly_best_link::connect(&d, PANEL)
            .await
            .expect("borrowed");
        crate::monthly_best_link::release(&d, lease).await;
        assert_eq!(monthly, edge, "{name}");
        let shown = show_art(&d, edge).await;
        assert_eq!(shown["success"], json!(true), "{name}: {shown}");
    }
}

#[tokio::test]
async fn a_panel_that_is_not_linked_has_the_size_of_its_model() {
    let d = Daemon::new();
    assert_eq!(d.panel_size(PANEL).await, None);
    let args = json!({"mac": PANEL, "name": "Pixoo64-light"});
    d.panels.linked(PANEL, &args, None);
    assert_eq!(d.panel_size(PANEL).await, Some(64));
}

/// Whether it has a radio is a fact of its model too.
#[tokio::test]
async fn a_renamed_panel_without_a_radio_is_not_tuned() {
    let d = renamed("Pixoo64-light").await;
    let tune = json!({"method": "radio.set_radio_frequency", "args": [911], "mac": PANEL});
    let reply = ask(&d, "device_call", tune).await;
    assert_eq!(reply["code"], json!("unsupported"), "{reply}");
}

#[cfg(feature = "ble")] // a build without it has no such page
#[tokio::test]
async fn a_page_of_art_goes_by_the_model_or_not_at_all() {
    let files = FakeServer::start(Server::Files, |_| json!({})).await;
    let page = json!({"mac": PANEL, "page": 0, "file_ids": ["group1/art"]});

    let unknown = over_serial("SomethingElse").await;
    asks_for_the_model(&ask(&unknown, "custom_art_push", page.clone()).await);
    assert_eq!(files.take_requests(), Vec::<String>::new());
    let panel = unknown.fleet.get(PANEL).await.expect("in the fleet");
    assert!(panel.screen().is_none(), "nothing was drawn");

    // Of a known one the art is fetched, and is none.
    let known = over_serial("Pixoo64-light").await;
    let reply = ask(&known, "custom_art_push", page).await;
    assert_eq!(reply["success"], json!(false), "{reply}");
    assert_eq!(files.take_requests().len(), 1, "{reply}");
}

#[tokio::test]
async fn a_panel_of_no_known_model_is_asked_about_and_sent_nothing() {
    let cloud = FakeServer::start(Server::Cloud, |_| json!({})).await;
    let d = linked_as("SomethingElse").await;

    let gallery = crate::cloud_cmds::gallery_size(&d, &json!({"mac": PANEL})).await;
    asks_for_the_model(&gallery.expect_err("refused"));
    let monthly = crate::monthly_best_link::connect(&d, PANEL).await;
    let why = monthly.expect_err("refused");
    assert!(why.contains("Which model is it?"), "{why}");

    // The caller's size does not stand in for the panel's.
    let run = json!({"address": PANEL, "device_size": 64});
    asks_for_the_model(&ask(&d, "hot_update", run).await);

    let shown = show_art(&d, 16).await;
    assert_eq!(shown["success"], json!(false), "{shown}");
    assert_eq!(sent(&d).await, json!([]));
    assert_eq!(cloud.take_requests(), Vec::<String>::new());
}

/// It lists the files of one size, so it is told which.
#[tokio::test]
async fn the_hot_list_is_not_guessed_for_a_size_nobody_gave() {
    let cloud = FakeServer::start(Server::Cloud, |_| json!({})).await;
    for no_size in [json!({}), json!({"device_size": -1})] {
        let reply = ask(&Daemon::new(), "hot_manifest", no_size).await;
        assert_eq!(reply["code"], json!("bad_request"), "{reply}");
    }
    assert_eq!(cloud.take_requests(), Vec::<String>::new());
    let reply = ask(&Daemon::new(), "hot_manifest", json!({"device_size": 64})).await;
    assert_eq!(reply["success"], json!(true), "{reply}");
    assert_eq!(cloud.take_requests().len(), 1);
}
