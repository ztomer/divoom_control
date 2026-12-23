//! A slow status subscriber gets the latest state for every key it missed,
//! not a hole and not a disconnect (P2.5).
//!
//! Subscribers share a 32-slot broadcast ring; one that fell behind was sent
//! `{"type":"lagged"}` notices and dropped past 64 lost events. A status
//! subscriber wants the CURRENT truth, so the server now resynchronises it
//! from the latest value of each key. Drives the real `serve` loop: one reader
//! stalls (reads nothing) while hundreds of updates to three keys go past,
//! then reads, and must end on the newest value of each key, with no gap
//! notice, and still be connected.

use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

use serde_json::{json, Value};
use tokio::io::AsyncWriteExt;
use tokio::net::{UnixListener, UnixStream};
use tokio::sync::broadcast;

use divoomd::events::Events;
use divoomd::protocol::{encode_message, Request};
use divoomd::socket_server::{serve, Handler};

mod ndjson;
use ndjson::next_line;

struct Bus(Arc<Events>);

impl Handler for Bus {
    fn handle<'a>(
        &'a self,
        _req: Request,
    ) -> std::pin::Pin<Box<dyn std::future::Future<Output = Value> + Send + 'a>> {
        Box::pin(async move { json!({ "success": true }) })
    }
    fn subscribe(&self) -> Option<broadcast::Receiver<Value>> {
        Some(self.0.subscribe())
    }
    fn events(&self) -> Option<Arc<Events>> {
        Some(self.0.clone())
    }
}

const UPDATES: u64 = 400;

/// The next event, which may be neither a hole nor a goodbye; `None` when the
/// server stays silent or has hung up.
async fn caught_up_event(slow: &mut UnixStream) -> Option<Value> {
    let ev = next_line(slow, Duration::from_secs(10)).await?;
    assert_ne!(ev["type"], "lagged", "a hole, not the latest state: {ev}");
    assert_ne!(ev["type"], "resubscribe", "dropped instead of caught up");
    Some(ev)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_stalled_reader_catches_up_to_the_latest_value_of_every_key() {
    let path = divoomd::socket_path::scratch_socket_path(&format!(
        "divoomd_conflate_{}.sock",
        std::process::id()
    ));
    let _ = std::fs::remove_file(&path);
    let bus = Events::new(divoomd::events::RING);
    let listener = Arc::new(UnixListener::bind(&path).expect("bind"));
    tokio::spawn(serve(
        listener,
        Arc::new(Bus(bus.clone())),
        8,
        Duration::from_secs(60),
    ));

    let mut slow = UnixStream::connect(&path).await.expect("connect");
    slow.write_all(&encode_message(&json!({ "command": "subscribe" })))
        .await
        .expect("write");
    let first = next_line(&mut slow, Duration::from_secs(3))
        .await
        .expect("initial");
    assert_eq!(first["type"], "status");

    // Stall: read nothing while every key is updated hundreds of times. The
    // padding fills the socket buffer, so the server's pump blocks on its
    // write and the ring laps it many times over.
    let pad = "x".repeat(2048);
    for n in 0..UPDATES {
        for mac in ["A", "B"] {
            let _ = bus.send(json!({ "type": "status", "mac": mac, "n": n, "pad": pad }));
        }
        let _ = bus.send(json!({ "type": "selection", "mac": "A", "n": n }));
        tokio::task::yield_now().await;
    }

    // Now read until every key has shown the newest value published. Nothing
    // on the way may say there was a hole. (The ring holds 32 events and the
    // stall was 1200, so the pump is behind whenever it runs next.)
    let newest = UPDATES - 1;
    let keys = ["status|A", "status|B", "selection|A"];
    let mut last: HashMap<String, u64> = HashMap::new();
    while !keys.iter().all(|key| last.get(*key) == Some(&newest)) {
        let ev = caught_up_event(&mut slow)
            .await
            .unwrap_or_else(|| panic!("silent before every key was at {newest}: {last:?}"));
        last.insert(Events::key(&ev), ev["n"].as_u64().expect("a number"));
    }

    // Still subscribed, and that was the END of the catching up: a fresh
    // update arrives, with no older value of any key before it.
    let _ = bus.send(json!({ "type": "status", "mac": "A", "n": UPDATES }));
    loop {
        let ev = caught_up_event(&mut slow)
            .await
            .expect("disconnected instead of conflated");
        if ev["n"] == json!(UPDATES) {
            break;
        }
        assert_eq!(ev["n"], json!(newest), "went back after catching up: {ev}");
    }
    let _ = std::fs::remove_file(&path);
}
