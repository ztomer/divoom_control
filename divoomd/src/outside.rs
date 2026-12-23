//! The ONE place the daemon gets the address of a server it does not run.
//!
//! The vendor's cloud and file hosts, the weather and the quote provider were
//! string constants in ten files, so nothing stood between a test and the
//! real host: a unit test signed in to the vendor as a guest on every push,
//! and the reply-code sweep did the same through `device_call`
//! (DV.TESTCLOUDREAL). Every request now takes its address from here -- a
//! fixed host through [`url`], an address read at run time (a panel's, the
//! owner's alert endpoint) through [`allowed`].
//!
//! Inside a cargo test binary an address that is not this machine ends the
//! process, with the address and the thread on stderr. It is an exit and not
//! an error or a panic because both can be swallowed: callers fall back when
//! the cloud fails, and a panic in a spawned task stays in its join handle.
//! A test that needs an answer puts a stand-in in place of the server
//! (`outside_tests::FakeServer`).
//!
//! Not covered: another program a test starts. The only one is `divoomd mcp`,
//! which speaks to a daemon's socket and builds no request of its own.

/// A server outside this machine that the daemon calls by a fixed address.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Server {
    /// The vendor's API: sign-in, galleries, dials, playlists.
    Cloud,
    /// The vendor's file host: artwork and hot-channel bodies.
    Files,
    /// The weather provider.
    Weather,
    /// The stock quote provider.
    Quotes,
}

impl Server {
    pub(crate) const fn address(self) -> &'static str {
        match self {
            Self::Cloud => "https://appin.divoom-gz.com",
            Self::Files => "https://fin.divoom-gz.com",
            Self::Weather => "https://wttr.in",
            Self::Quotes => "https://query1.finance.yahoo.com",
        }
    }
}

/// The URL of `path` on `server`; `path` has no leading slash.
#[must_use]
pub fn url(server: Server, path: &str) -> String {
    #[cfg(test)]
    if let Some(stand_in) = crate::outside_tests::stand_in(server) {
        return allowed(format!("{stand_in}/{path}"));
    }
    allowed(format!("{}/{path}", server.address()))
}

/// `url`, once it is known that this process may ask it: any address in the
/// product, only this machine's in a test.
#[must_use]
pub fn allowed(url: String) -> String {
    let in_a_test = cfg!(test) || crate::home::under_test_harness();
    allowed_or(url, in_a_test, end_the_test_run)
}

pub(crate) fn allowed_or(url: String, in_a_test: bool, refuse: fn(&str) -> !) -> String {
    if in_a_test && !is_this_machine(&url) {
        refuse(&url);
    }
    url
}

/// Whether `url` names this machine by its loopback address or name. An
/// address that does not parse is not known to be, so it is not.
fn is_this_machine(url: &str) -> bool {
    let Ok(parsed) = reqwest::Url::parse(url) else {
        return false;
    };
    let host = parsed.host_str().unwrap_or("");
    host == "localhost"
        || host
            .trim_matches(['[', ']'])
            .parse::<std::net::IpAddr>()
            .is_ok_and(|ip| ip.is_loopback())
}

fn end_the_test_run(url: &str) -> ! {
    use std::io::Write as _;
    let thread = std::thread::current();
    // Straight to stderr: the test harness holds back `eprintln!` output, and
    // the exit would drop it.
    let _ = writeln!(
        std::io::stderr(),
        "a test asked for {url} (thread {}): no test may reach a server outside this machine; \
         use outside_tests::FakeServer\n{}",
        thread.name().unwrap_or("unnamed"),
        std::backtrace::Backtrace::force_capture()
    );
    std::process::exit(101)
}
