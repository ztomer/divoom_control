// NOTE: `serve` BORROWS its listener so the daemon can keep the socket's
// inode pinned until after its ownership check (see socket_owner). These
// harnesses `tokio::spawn` it, which needs 'static, so they leak the
// listener for the life of the test process -- deliberate, and bounded.
//! End-to-end socket-server behavior over a real unix socket, in-process: a client
//! connects, sends NDJSON requests, and reads NDJSON replies. Proves the
//! request/reply transport works independently of any device (hardware-free).

use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;

use divoomd::connections::Connections;
use divoomd::protocol::{encode_message, iter_messages, make_request, Request};
use divoomd::socket_server::{
    serve, serve_connection, Handler, CONNECTION_IDLE_TIMEOUT, LAG_BUDGET, MAX_CONNECTIONS,
};
use divoomd::subscriptions::{Registry, RENEGOTIATE_AFTER};
use serde_json::{json, Value};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{UnixListener, UnixStream};

/// Stub handler: echoes the command back, and surfaces args/token so the test can
/// assert the request was parsed correctly.
struct Echo {
    tx: tokio::sync::broadcast::Sender<Value>,
}
impl Echo {
    fn new() -> Self {
        let (tx, _) = tokio::sync::broadcast::channel(10);
        Self { tx }
    }
}
impl Handler for Echo {
    fn handle<'a>(&'a self, req: Request) -> Pin<Box<dyn Future<Output = Value> + Send + 'a>> {
        Box::pin(async move {
            json!({
                "success": true,
                "echo": req.command,
                "args": req.args,
                "token": req.token,
            })
        })
    }
    fn subscribe(&self) -> Option<tokio::sync::broadcast::Receiver<Value>> {
        Some(self.tx.subscribe())
    }
}

fn temp_sock(tag: &str) -> std::path::PathBuf {
    // short path (macOS unix-socket paths are limited to ~104 bytes)
    divoomd::socket_path::scratch_socket_path(&format!(
        "divoomd_{}_{}.sock",
        tag,
        std::process::id()
    ))
}

async fn read_one_line(stream: &mut UnixStream) -> Vec<u8> {
    let mut buf = Vec::new();
    let mut tmp = [0u8; 1024];
    loop {
        let n = stream.read(&mut tmp).await.unwrap();
        if n == 0 {
            break;
        }
        buf.extend_from_slice(&tmp[..n]);
        if buf.contains(&b'\n') {
            break;
        }
    }
    buf
}

#[tokio::test(flavor = "multi_thread")]
async fn request_reply_round_trip() {
    let path = temp_sock("rr");
    let _ = std::fs::remove_file(&path);
    let listener = UnixListener::bind(&path).unwrap();
    tokio::spawn(serve(
        Arc::new(listener),
        Arc::new(Echo::new()),
        MAX_CONNECTIONS,
        CONNECTION_IDLE_TIMEOUT,
    ));

    let mut client = UnixStream::connect(&path).await.unwrap();
    let req = make_request("scan", Some(json!({"timeout": 5})), Some("tok".into()));
    client
        .write_all(&encode_message(&serde_json::to_value(&req).unwrap()))
        .await
        .unwrap();

    let line = read_one_line(&mut client).await;
    let (msgs, _rem) = iter_messages(&line);
    assert_eq!(msgs.len(), 1);
    assert_eq!(
        *msgs[0].as_ref().unwrap(),
        json!({"success": true, "echo": "scan", "args": {"timeout": 5}, "token": "tok"})
    );

    let _ = std::fs::remove_file(&path);
}

#[tokio::test(flavor = "multi_thread")]
async fn two_pipelined_requests_get_two_replies() {
    let path = temp_sock("pipe");
    let _ = std::fs::remove_file(&path);
    let listener = UnixListener::bind(&path).unwrap();
    tokio::spawn(serve(
        Arc::new(listener),
        Arc::new(Echo::new()),
        MAX_CONNECTIONS,
        CONNECTION_IDLE_TIMEOUT,
    ));

    let mut client = UnixStream::connect(&path).await.unwrap();
    // send two requests back-to-back in one write
    let mut payload = encode_message(&serde_json::to_value(make_request("a", None, None)).unwrap());
    payload.extend(encode_message(
        &serde_json::to_value(make_request("b", None, None)).unwrap(),
    ));
    client.write_all(&payload).await.unwrap();

    // read until we have two newline-terminated lines
    let mut buf = Vec::new();
    let mut tmp = [0u8; 1024];
    // Two newline-terminated lines: the buffer splits into three pieces.
    while buf.split(|&b| b == b'\n').count() < 3 {
        let n = client.read(&mut tmp).await.unwrap();
        if n == 0 {
            break;
        }
        buf.extend_from_slice(&tmp[..n]);
    }
    let (msgs, _rem) = iter_messages(&buf);
    assert_eq!(msgs.len(), 2);
    assert_eq!(msgs[0].as_ref().unwrap()["echo"], json!("a"));
    assert_eq!(msgs[1].as_ref().unwrap()["echo"], json!("b"));

    let _ = std::fs::remove_file(&path);
}

#[tokio::test(flavor = "multi_thread")]
async fn malformed_line_gets_error_reply() {
    let path = temp_sock("bad");
    let _ = std::fs::remove_file(&path);
    let listener = UnixListener::bind(&path).unwrap();
    tokio::spawn(serve(
        Arc::new(listener),
        Arc::new(Echo::new()),
        MAX_CONNECTIONS,
        CONNECTION_IDLE_TIMEOUT,
    ));

    let mut client = UnixStream::connect(&path).await.unwrap();
    // valid JSON but not a Request (no "command") -> error reply, connection stays up
    client
        .write_all(b"{\"not\":\"a request\"}\n")
        .await
        .unwrap();
    let line = read_one_line(&mut client).await;
    let (msgs, _rem) = iter_messages(&line);
    assert_eq!(msgs[0].as_ref().unwrap()["success"], json!(false));
    assert!(msgs[0].as_ref().unwrap()["error"]
        .as_str()
        .unwrap()
        .contains("bad request"));

    let _ = std::fs::remove_file(&path);
}

#[tokio::test(flavor = "multi_thread")]
async fn subscription_and_event_broadcast() {
    let path = temp_sock("sub");
    let _ = std::fs::remove_file(&path);
    let listener = UnixListener::bind(&path).unwrap();
    let handler = Arc::new(Echo::new());
    tokio::spawn(serve(
        Arc::new(listener),
        handler.clone(),
        MAX_CONNECTIONS,
        CONNECTION_IDLE_TIMEOUT,
    ));

    let mut client = UnixStream::connect(&path).await.unwrap();
    let req = make_request("subscribe", None, None);
    client
        .write_all(&encode_message(&serde_json::to_value(&req).unwrap()))
        .await
        .unwrap();

    // 1. Initial status event
    let line = read_one_line(&mut client).await;
    let (msgs, _rem) = iter_messages(&line);
    assert_eq!(msgs.len(), 1);
    assert_eq!(msgs[0].as_ref().unwrap()["type"], json!("status"));
    assert_eq!(msgs[0].as_ref().unwrap()["state"], json!("idle"));

    // 2. Broadcast a custom event
    let event = json!({
        "type": "notification",
        "app_type": 1,
        "title": "Hello",
        "body": "World"
    });
    handler.tx.send(event.clone()).unwrap();

    // Read the broadcast event
    let line2 = read_one_line(&mut client).await;
    let (msgs2, _rem) = iter_messages(&line2);
    assert_eq!(msgs2.len(), 1);
    assert_eq!(msgs2[0].as_ref().unwrap(), &event);

    let _ = std::fs::remove_file(&path);
}

/// Serve one in-memory client that sends `requests`, each a line, and closes its
/// sending side; the replies, in order. `token` is what the listener asks for.
async fn replies_to(
    handler: Arc<impl Handler>,
    token: Option<&str>,
    requests: &[Value],
) -> Vec<Value> {
    let (mut client, served) = tokio::io::duplex(64 * 1024);
    for request in requests {
        client.write_all(&encode_message(request)).await.unwrap();
    }
    client.shutdown().await.unwrap();
    serve_connection(
        served,
        handler,
        token.is_some(),
        token.map(str::to_string),
        CONNECTION_IDLE_TIMEOUT,
        Registry::new(1, RENEGOTIATE_AFTER),
        Connections::new().open("tcp", None),
    )
    .await
    .unwrap();
    let mut said = Vec::new();
    client.read_to_end(&mut said).await.unwrap();
    let (lines, rest) = iter_messages(&said);
    assert!(rest.is_empty(), "half a line: {rest:?}");
    lines.into_iter().map(|line| line.unwrap()).collect()
}

#[tokio::test]
async fn a_request_without_the_token_is_refused_and_the_connection_goes_on() {
    let said = replies_to(
        Arc::new(Echo::new()),
        Some("secret"),
        &[
            json!({ "command": "ping" }),
            json!({ "command": "ping", "token": "wrong!" }),
            json!({ "command": "ping", "token": "secret" }),
        ],
    )
    .await;
    assert_eq!(said.len(), 3, "{said:?}");
    assert_eq!(said[0]["code"], json!("unauthorized"));
    assert_eq!(said[1]["code"], json!("unauthorized"));
    assert_eq!(said[2]["echo"], json!("ping"));
}

/// A handler with no event stream.
struct NoEvents;
impl Handler for NoEvents {
    fn handle<'a>(&'a self, _req: Request) -> Pin<Box<dyn Future<Output = Value> + Send + 'a>> {
        Box::pin(async move { json!({ "success": true }) })
    }
}

#[tokio::test]
async fn subscribing_where_there_are_no_events_is_answered_and_the_connection_goes_on() {
    let requests = [
        json!({ "command": "subscribe" }),
        json!({ "command": "ping" }),
    ];
    let said = replies_to(Arc::new(NoEvents), None, &requests).await;
    assert_eq!(said.len(), 2, "{said:?}");
    assert_eq!(said[0]["code"], json!("unsupported"));
    assert_eq!(said[1]["success"], json!(true));
}

/// A handler whose subscriber has lost `lost` events by the time it is first
/// served, with no conflating bus to catch it up.
struct Lossy {
    tx: tokio::sync::broadcast::Sender<Value>,
    lost: u64,
}
impl Handler for Lossy {
    fn handle<'a>(&'a self, _req: Request) -> Pin<Box<dyn Future<Output = Value> + Send + 'a>> {
        Box::pin(async move { json!({ "success": true }) })
    }
    fn subscribe(&self) -> Option<tokio::sync::broadcast::Receiver<Value>> {
        Some(self.tx.subscribe())
    }
    /// Asked for once the subscription stands: `lost` events more than the ring holds.
    fn initial_status(&self) -> Value {
        for i in 0..=self.lost {
            let _ = self.tx.send(json!({ "type": "tick", "i": i }));
        }
        json!({ "type": "status" })
    }
}

#[tokio::test]
async fn a_subscriber_past_the_lag_budget_is_told_what_it_lost_and_dropped() {
    let (tx, _) = tokio::sync::broadcast::channel(1);
    let lost = LAG_BUDGET + 1;
    let (mut client, served) = tokio::io::duplex(64 * 1024);
    let subscribe = encode_message(&json!({ "command": "subscribe" }));
    client.write_all(&subscribe).await.unwrap();
    // The client's side stays open: the server is the one that ends this.
    serve_connection(
        served,
        Arc::new(Lossy { tx, lost }),
        false,
        None,
        CONNECTION_IDLE_TIMEOUT,
        Registry::new(1, RENEGOTIATE_AFTER),
        Connections::new().open("unix", None),
    )
    .await
    .unwrap();
    let mut said = Vec::new();
    client.read_to_end(&mut said).await.unwrap();
    let (lines, _) = iter_messages(&said);
    let said: Vec<Value> = lines.into_iter().map(|line| line.unwrap()).collect();
    let gap = json!({ "type": "lagged", "dropped": lost, "dropped_total": lost });
    assert_eq!(said, [json!({ "type": "status" }), gap]);
}
