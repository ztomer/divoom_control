//! No test reaches a server outside this machine (DV.TESTCLOUDREAL), and the
//! stand-in a test uses instead.

use std::cell::RefCell;
use std::sync::{Arc, Mutex};

use serde_json::Value;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};

use crate::outside::Server;

thread_local! {
    /// Per thread, not per process: tests run side by side, and one test's
    /// fake must neither answer nor count another test's request.
    static STAND_INS: RefCell<Vec<(Server, String)>> = const { RefCell::new(Vec::new()) };
}

/// The address that stands in for `server` on this thread, if a test set one.
pub fn stand_in(server: Server) -> Option<String> {
    STAND_INS.with_borrow(|all| {
        all.iter()
            .find(|(s, _)| *s == server)
            .map(|(_, address)| address.clone())
    })
}

/// A server on a free loopback port that stands in for a real one until it is
/// dropped, and remembers the path of every request it got.
///
/// It serves the thread that started it, so the test runs on a current-thread
/// runtime (`#[tokio::test]`'s default).
pub struct FakeServer {
    server: Server,
    requests: Arc<Mutex<Vec<String>>>,
    task: tokio::task::JoinHandle<()>,
}

impl FakeServer {
    /// Stand in for `server`; `answer` gives the JSON reply to a path.
    pub async fn start(server: Server, answer: fn(&str) -> Value) -> Self {
        assert!(stand_in(server).is_none(), "{server:?} has a stand-in");
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("a free port");
        let address = listener.local_addr().expect("a bound port");
        let requests = Arc::new(Mutex::new(Vec::new()));
        let seen = requests.clone();
        let task = tokio::spawn(async move {
            while let Ok((stream, _)) = listener.accept().await {
                serve_one(stream, &seen, answer).await;
            }
        });
        STAND_INS.with_borrow_mut(|all| all.push((server, format!("http://{address}"))));
        Self {
            server,
            requests,
            task,
        }
    }

    /// The paths asked for since the last call, oldest first.
    pub fn take_requests(&self) -> Vec<String> {
        std::mem::take(&mut *self.requests.lock().unwrap())
    }
}

impl Drop for FakeServer {
    fn drop(&mut self) {
        self.task.abort();
        STAND_INS.with_borrow_mut(|all| all.retain(|(s, _)| *s != self.server));
    }
}

/// Read one whole request, note its path, answer it and close.
async fn serve_one(mut stream: TcpStream, seen: &Mutex<Vec<String>>, answer: fn(&str) -> Value) {
    let mut request = Vec::new();
    while !is_whole(&request) {
        if !matches!(stream.read_buf(&mut request).await, Ok(n) if n > 0) {
            return;
        }
    }
    let head = String::from_utf8_lossy(&request);
    let path = head
        .split_whitespace()
        .nth(1)
        .unwrap_or("")
        .trim_start_matches('/')
        .to_string();
    let body = answer(&path).to_string();
    seen.lock().unwrap().push(path);
    let reply = format!(
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    let _ = stream.write_all(reply.as_bytes()).await;
}

/// Whether `request` holds its headers and the body length they announce.
fn is_whole(request: &[u8]) -> bool {
    let text = String::from_utf8_lossy(request);
    let Some((head, body)) = text.split_once("\r\n\r\n") else {
        return false;
    };
    let announced = head
        .lines()
        .filter_map(|line| line.split_once(':'))
        .find(|(name, _)| name.eq_ignore_ascii_case("content-length"))
        .and_then(|(_, n)| n.trim().parse::<usize>().ok())
        .unwrap_or(0);
    body.len() >= announced
}

mod tests {
    use super::*;
    use crate::outside::{allowed_or, url};
    use crate::reply_shape_scan_tests::tests::{is_test_file, production_lines, walk};
    use serde_json::json;
    use std::path::Path;

    fn refused(url: &str) -> ! {
        panic!("refused {url}")
    }

    fn is_refused(url: &str, in_a_test: bool) -> bool {
        std::panic::catch_unwind(|| allowed_or(url.to_string(), in_a_test, refused)).is_err()
    }

    #[test]
    fn a_test_may_ask_this_machine_and_nothing_else() {
        for here in [
            "http://127.0.0.1:9000/divoom_api",
            "http://localhost:80/x",
            "http://[::1]:80/x",
        ] {
            assert!(!is_refused(here, true), "{here}");
        }
        for outside in [
            "https://appin.divoom-gz.com/User/NewGuest",
            "https://wttr.in/",
            "http://192.168.1.50:9000/divoom_api",
            "http://127.0.0.1.example.com/",
            "http://localhost.example.com/",
            "http://127.0.0.1@example.com/",
            "not an address",
        ] {
            assert!(is_refused(outside, true), "{outside}");
            assert!(!is_refused(outside, false), "the product asks {outside}");
        }
        for server in [
            Server::Cloud,
            Server::Files,
            Server::Weather,
            Server::Quotes,
        ] {
            assert!(is_refused(server.address(), true), "{server:?}");
        }
    }

    #[test]
    fn this_binary_counts_as_a_test_without_being_told() {
        // An integration test links the library as the product has it, without
        // `cfg(test)`: there only the binary's own name says it is a test.
        assert!(crate::home::under_test_harness());
    }

    #[tokio::test]
    async fn a_stand_in_answers_until_it_is_dropped() {
        let fake = FakeServer::start(Server::Weather, |path| json!({ "asked": path })).await;
        let at = url(Server::Weather, "Paris");
        let reply: Value = reqwest::get(&at).await.unwrap().json().await.unwrap();
        assert_eq!(reply, json!({"asked": "Paris"}));
        assert_eq!(fake.take_requests(), ["Paris"]);
        assert_eq!(fake.take_requests(), [""; 0], "taken once");
        drop(fake);
        assert_eq!(stand_in(Server::Weather), None);
    }

    /// Where `src` writes a web address of its own.
    fn own_addresses(src: &str) -> Vec<usize> {
        production_lines(src)
            .into_iter()
            .filter(|(_, line)| !line.trim_start().starts_with("//"))
            .filter(|(_, line)| line.contains("\"http://") || line.contains("\"https://"))
            .map(|(n, _)| n)
            .collect()
    }

    /// An address written anywhere else would go round the refusal.
    #[test]
    fn only_this_module_names_a_server() {
        let planted =
            "// \"https://a\"\nlet u = \"https://a\";\nlet v = format!(\"http://{ip}\");\n";
        assert_eq!(own_addresses(planted), [2, 3], "the scan sees them");

        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut files = Vec::new();
        walk(&root, &mut files);
        let mut found = Vec::new();
        for file in files.iter().filter(|f| !is_test_file(f)) {
            let name = file.strip_prefix(&root).expect("under src");
            // `lan.rs` builds a panel's address and passes it to `allowed`.
            if name == Path::new("outside.rs") || name == Path::new("lan.rs") {
                continue;
            }
            let src = std::fs::read_to_string(file).expect("read a source file");
            for n in own_addresses(&src) {
                found.push(format!("{}:{n}", name.display()));
            }
        }
        assert!(found.is_empty(), "use outside::url: {found:?}");
    }
}
