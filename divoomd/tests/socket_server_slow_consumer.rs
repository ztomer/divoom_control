//! Slow-consumer hardening: a peer that stops READING must never pin the
//! resource it holds.
//!
//! Split out of `socket_server_hardening.rs` (500-line cap). These two tests are
//! one class in two places -- a subscriber pinning its registry slot, and a
//! request/reply client pinning its connection permit -- and both were live at
//! different times, so they belong side by side.
//!
//! The daemon gives a peer 10 s to drain one write. The handlers here give their
//! own short limit (`Handler::write_timeout`), so no test waits the real one out;
//! what the default is, and that a peer is dropped at the limit its handler
//! gives, is measured on tokio's paused clock.
//!
//! NOTE: `serve` BORROWS its listener, and these harnesses `tokio::spawn` it,
//! which needs 'static -- so the listener is leaked for the life of the test
//! process. Deliberate, and bounded.

use std::sync::Arc;
use std::time::Duration;

use serde_json::{json, Value};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream, UnixListener, UnixStream};
use tokio::sync::broadcast;

use divoomd::connections::Connections;
use divoomd::events::Events;
use divoomd::protocol::{encode_message, Request};
use divoomd::socket_server::{serve, serve_connection, serve_tcp, Handler};
use divoomd::subscriptions::{Registry, RENEGOTIATE_AFTER};

mod ndjson;
use ndjson::next_line;

/// How long the stubs of the two slot tests let a peer stall one write.
const SHORT: Duration = Duration::from_millis(300);

/// Handler that supports `subscribe`; the test drives the broadcast itself.
struct SilentSubStub {
    tx: broadcast::Sender<Value>,
}
impl Handler for SilentSubStub {
    fn handle<'a>(
        &'a self,
        _req: Request,
    ) -> std::pin::Pin<Box<dyn std::future::Future<Output = Value> + Send + 'a>> {
        Box::pin(async move { json!({ "success": true }) })
    }
    fn subscribe(&self) -> Option<broadcast::Receiver<Value>> {
        Some(self.tx.subscribe())
    }
    fn write_timeout(&self) -> Duration {
        SHORT
    }
}

fn temp_sock(name: &str) -> std::path::PathBuf {
    let p = divoomd::socket_path::scratch_socket_path(&format!(
        "divoomd_{name}_{}.sock",
        std::process::id()
    ));
    let _ = std::fs::remove_file(&p);
    p
}

/// A subscriber that stops READING is disconnected, and cannot pin its slot.
///
/// This is the residual half of the 2026-09-07 wedge, found by a literature
/// survey after the registry shipped. A non-reading peer is not idle (we have
/// events for it) and has not closed (no EOF); its socket buffer absorbs writes
/// until it fills, after which `write_all` blocks forever. Because the body of a
/// chosen `select!` arm runs to completion, that stall makes the eviction arm,
/// the idle deadline and the read arm all unreachable — so the subscriber holds
/// its registry slot permanently and cannot be reclaimed.
///
/// The fix is a write deadline then disconnect, which is what NATS and Redis
/// both do with a slow consumer. The test proves the SLOT comes back, which is
/// the property that failed, not merely that the write returned.
#[tokio::test]
async fn a_subscriber_that_stops_reading_is_dropped_and_frees_its_slot() {
    let path = temp_sock("noread");
    let listener = UnixListener::bind(&path).unwrap();
    let (tx, _rx) = broadcast::channel::<Value>(4);
    let feed = tx.clone();
    // Capacity 2 -> subscription budget 1, so the stalled subscriber holds the
    // ONLY slot: if it is never reclaimed, nobody else can ever subscribe.
    tokio::spawn(serve(
        Arc::new(listener),
        Arc::new(SilentSubStub { tx }),
        2,
        Duration::from_secs(120),
    ));

    let mut deaf = UnixStream::connect(&path).await.unwrap();
    deaf.write_all(encode_message(&json!({ "command": "subscribe" })).as_slice())
        .await
        .unwrap();
    // Read ONLY the initial status, then never again.
    let mut buf = [0u8; 256];
    let n = tokio::time::timeout(Duration::from_secs(2), deaf.read(&mut buf))
        .await
        .expect("initial status")
        .unwrap();
    assert!(n > 0);

    // Push enough traffic to fill the socket buffer and stall the write.
    tokio::spawn(async move {
        let payload = "x".repeat(4096);
        for i in 0..20_000 {
            if feed
                .send(json!({ "type": "tick", "i": i, "pad": payload }))
                .is_err()
            {
                break;
            }
            tokio::task::yield_now().await;
        }
    });

    // The slot must come back: a fresh client can subscribe. Under the old code
    // the stalled task held it forever and this timed out.
    let deadline = tokio::time::Instant::now() + Duration::from_secs(30);
    loop {
        assert!(
            tokio::time::Instant::now() < deadline,
            "the stalled subscriber never released its slot"
        );
        let mut fresh = UnixStream::connect(&path).await.unwrap();
        fresh
            .write_all(encode_message(&json!({ "command": "subscribe" })).as_slice())
            .await
            .unwrap();
        // One LINE, not one read: once subscribed, the status and the first
        // ticks can arrive in a single chunk (seen at load ~140, where a
        // `read` + parse died on "trailing characters").
        let Some(v) = next_line(&mut fresh, Duration::from_secs(2)).await else {
            continue;
        };
        if v["type"] == json!("status") {
            break; // slot reclaimed, we are subscribed
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let _ = std::fs::remove_file(&path);
    drop(deaf);
}

/// The framing every socket-server test relies on (`ndjson::next_line`): two
/// events written in ONE chunk come back as two values, in order, and a line
/// split across chunks comes back whole. The read-then-parse this replaced fails the first half
/// with "trailing characters", which is how it went red under load.
#[tokio::test]
async fn next_line_splits_one_chunk_into_its_lines_and_joins_a_split_line() {
    let (mut a, mut b) = UnixStream::pair().unwrap();
    let mut two = encode_message(&json!({ "type": "status" }));
    two.extend_from_slice(encode_message(&json!({ "type": "tick", "i": 0 })).as_slice());
    a.write_all(&two).await.unwrap();
    let half = encode_message(&json!({ "type": "tick", "i": 1 }));
    let (head, tail) = half.split_at(half.len() / 2);
    a.write_all(head).await.unwrap();

    let limit = Duration::from_secs(5);
    let status = next_line(&mut b, limit).await;
    assert_eq!(status, Some(json!({ "type": "status" })));
    let first = next_line(&mut b, limit).await;
    assert_eq!(first, Some(json!({ "type": "tick", "i": 0 })));
    a.write_all(tail).await.unwrap();
    let second = next_line(&mut b, limit).await;
    assert_eq!(second, Some(json!({ "type": "tick", "i": 1 })));
    drop(a);
    assert_eq!(next_line(&mut b, limit).await, None, "EOF is no line");
}

/// Handler whose reply to `flood` is large, so a client that stops reading fills
/// the socket buffer within a few of them; to anything else it answers briefly.
struct BigReplyStub;
impl Handler for BigReplyStub {
    fn handle<'a>(
        &'a self,
        req: Request,
    ) -> std::pin::Pin<Box<dyn std::future::Future<Output = Value> + Send + 'a>> {
        let pad = if req.command == "flood" { 64 * 1024 } else { 0 };
        Box::pin(async move { json!({ "success": true, "pad": "x".repeat(pad) }) })
    }
    fn write_timeout(&self) -> Duration {
        SHORT
    }
}

/// A REQUEST/REPLY client that stops reading must not pin its connection slot.
///
/// The sibling of `a_subscriber_that_stops_reading_is_dropped_and_frees_its_slot`,
/// and the half that was still live: the write deadline had been applied by hand
/// to the two writes inside the subscriber `select!`, which left the ten other
/// `write_all` calls -- the whole request/reply path -- unbounded. A client that
/// pipelines requests and never reads the replies fills the socket buffer, the
/// reply write blocks forever, and the connection holds its permit for as long as
/// the process lives. At the cap that is the same total-deafness failure the
/// connection budget exists to prevent, reached one stuck client at a time.
///
/// Asserts the SLOT comes back, not merely that a write returned -- the permit is
/// the resource that was leaking.
#[tokio::test]
async fn a_request_client_that_stops_reading_frees_its_connection_slot() {
    let path = temp_sock("deafreq");
    let listener = UnixListener::bind(&path).unwrap();
    // Capacity 1: the deaf client holds the ONLY slot, so a second client is
    // refused for exactly as long as the first is not reclaimed.
    tokio::spawn(serve(
        Arc::new(listener),
        Arc::new(BigReplyStub),
        1,
        Duration::from_secs(120),
    ));

    // One answered request, read to its end: the deaf client is admitted and
    // holds the slot before anyone else asks.
    let ping = encode_message(&json!({ "command": "ping" }));
    let mut deaf = UnixStream::connect(&path).await.unwrap();
    deaf.write_all(&ping).await.unwrap();
    let v = next_line(&mut deaf, Duration::from_secs(5))
        .await
        .expect("the first client is served");
    assert_eq!(v["success"], json!(true), "got {v}");

    // While it holds the slot, the cap is full and a newcomer is refused. Proving the
    // refusal first is what makes the reclaim below mean something: without it a
    // pass could just mean the deaf client was never admitted at all. It is asked
    // before the stall, so no write limit is running that it could lose a race to.
    let mut refused = UnixStream::connect(&path).await.unwrap();
    refused.write_all(&ping).await.unwrap();
    let v = next_line(&mut refused, Duration::from_secs(5))
        .await
        .expect("a full daemon must still answer");
    assert_eq!(v["code"], json!("resource_exhausted"), "got {v}");
    drop(refused);

    // Pipeline enough requests that the replies cannot fit in the socket
    // buffer, then never read a byte.
    let flood = encode_message(&json!({ "command": "flood" }));
    deaf.write_all(&flood.repeat(64)).await.unwrap();

    // The slot must come back once the write deadline expires. Under the
    // unbounded write it never did.
    let deadline = tokio::time::Instant::now() + Duration::from_secs(60);
    loop {
        assert!(
            tokio::time::Instant::now() < deadline,
            "the deaf request client never released its connection slot"
        );
        let mut fresh = UnixStream::connect(&path).await.unwrap();
        fresh
            .write_all(encode_message(&json!({ "command": "ping" })).as_slice())
            .await
            .unwrap();
        let Some(v) = next_line(&mut fresh, Duration::from_secs(5)).await else {
            continue;
        };
        if v["success"] == json!(true) {
            break; // served: the permit was reclaimed
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let _ = std::fs::remove_file(&path);
    drop(deaf);
}

/// Serve one in-memory peer that sends `command` and never reads, and say how
/// long (on the paused clock) the server kept it and how it ended. The peer
/// takes `room` bytes before a write to it stalls.
async fn served_a_deaf_peer(
    handler: Arc<impl Handler>,
    command: &str,
    room: usize,
) -> (Duration, std::io::Result<()>) {
    let (mut deaf, served) = tokio::io::duplex(room);
    deaf.write_all(&encode_message(&json!({ "command": command })))
        .await
        .unwrap();
    let tracked = Connections::new().open("unix", None);
    let started = tokio::time::Instant::now();
    let ended = serve_connection(
        served,
        handler,
        false,
        None,
        Duration::from_secs(120),
        Registry::new(1, RENEGOTIATE_AFTER),
        tracked,
    )
    .await;
    drop(deaf);
    (started.elapsed(), ended)
}

/// The limit is the handler's: the peer is dropped at the one it gives, on the
/// request path and on the subscriber's, and the message names that limit.
#[tokio::test(start_paused = true)]
async fn a_peer_that_never_reads_is_dropped_at_the_limit_its_handler_gives() {
    let (kept, ended) = served_a_deaf_peer(Arc::new(BigReplyStub), "flood", 64).await;
    let e = ended.expect_err("the stalled reply ends the connection");
    assert_eq!(e.kind(), std::io::ErrorKind::TimedOut, "{e}");
    assert!(e.to_string().contains("300ms"), "{e}");
    assert_eq!(kept, SHORT);

    let (tx, _rx) = broadcast::channel::<Value>(4);
    let (kept, ended) = served_a_deaf_peer(Arc::new(SilentSubStub { tx }), "subscribe", 64).await;
    let e = ended.expect_err("the stalled status line ends the subscription");
    assert_eq!(e.kind(), std::io::ErrorKind::TimedOut, "{e}");
    assert_eq!(kept, SHORT);
}

/// A handler with the daemon's conflating bus, whose subscriber has missed events
/// by the time it is first served.
struct BehindStub(Arc<Events>);
impl Handler for BehindStub {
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
    /// Asked for once the subscription stands: more events than the ring holds.
    fn initial_status(&self) -> Value {
        for i in 0..4 {
            let _ = self
                .0
                .send(json!({ "type": "tick", "mac": format!("P{i}"), "pad": "x".repeat(1024) }));
        }
        json!({ "type": "status" })
    }
    fn write_timeout(&self) -> Duration {
        SHORT
    }
}

/// The resync of a subscriber that fell behind is bounded by the same limit.
#[tokio::test(start_paused = true)]
async fn a_subscriber_that_never_reads_its_resync_is_dropped_at_the_limit() {
    let behind = Arc::new(BehindStub(Events::new(2)));
    // The status line fits; the first event of the resync does not.
    let (kept, ended) = served_a_deaf_peer(behind, "subscribe", 256).await;
    assert!(ended.is_ok(), "{ended:?}");
    assert_eq!(kept, SHORT);
}

/// The TCP listener refuses a client at its cap as the unix one does.
#[tokio::test]
async fn a_full_tcp_listener_answers_that_it_is_full() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let at = listener.local_addr().unwrap();
    let idle = Duration::from_secs(120);
    tokio::spawn(serve_tcp(
        listener,
        Arc::new(PlainStub),
        "t".into(),
        1,
        idle,
    ));

    let ping = encode_message(&json!({ "command": "ping", "token": "t" }));
    let limit = Duration::from_secs(5);
    let mut holder = TcpStream::connect(at).await.unwrap();
    holder.write_all(&ping).await.unwrap();
    let v = next_line(&mut holder, limit).await.expect("served");
    assert_eq!(v["success"], json!(true), "got {v}");

    let mut refused = TcpStream::connect(at).await.unwrap();
    refused.write_all(&ping).await.unwrap();
    let v = next_line(&mut refused, limit).await.expect("answered");
    assert_eq!(v["code"], json!("resource_exhausted"), "got {v}");
}

/// A handler that says nothing gets the daemon's limit, 10 s.
struct PlainStub;
impl Handler for PlainStub {
    fn handle<'a>(
        &'a self,
        _req: Request,
    ) -> std::pin::Pin<Box<dyn std::future::Future<Output = Value> + Send + 'a>> {
        Box::pin(async move { json!({ "success": true, "pad": "x".repeat(1024) }) })
    }
}

#[tokio::test(start_paused = true)]
async fn a_peer_has_ten_seconds_to_drain_a_write_unless_the_handler_says_otherwise() {
    let (kept, ended) = served_a_deaf_peer(Arc::new(PlainStub), "ping", 64).await;
    let e = ended.expect_err("the stalled reply ends the connection");
    assert!(e.to_string().contains("within 10s"), "{e}");
    assert_eq!(kept, Duration::from_secs(10));
}
