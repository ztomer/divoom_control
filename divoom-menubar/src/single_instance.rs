//! One `divoom-menubar` per user: the same build is reused, a different one
//! replaces it (D.HELPER, P1.18, DV.MENUBARREPLACE).
//!
//! On 2026-11-02 the owner's menu bar showed TWO Divoom status items: two
//! agents, pid 42068 and pid 30142, from the same binary. The app's only
//! guard was in the GUI -- `pgrep -x divoom-menubar` before spawning one --
//! and `pgrep` EXCLUDES ITS OWN ANCESTORS by default. "Launch Dashboard"
//! makes the GUI a child of the running agent, so the GUI's `pgrep` could not
//! see the very agent that launched it and spawned a second. A guard that
//! lives in one caller is a guard every other caller (a shell, a test, an
//! installer, an older app) walks around.
//!
//! So the rule lives in the binary, where no caller can miss it:
//!
//! * an agent runs only while it holds an exclusive `flock` on
//!   `<run dir>/divoom-menubar.lock` for its whole life (the kernel drops the
//!   lock when the process dies, however it dies, so a crash never strands
//!   it); and
//! * the holder listens on `<run dir>/divoom-menubar.sock`. A new agent that
//!   finds the lock held asks the holder to step down (`replace`), and waits
//!   for the lock. A reinstall therefore REPLACES the agent instead of
//!   adding one -- the newest binary is the one the user just installed.
//! * before asking, the new agent asks `same <identity>`: when the incumbent
//!   is the SAME build (same binary file, arguments and relaunch environment,
//!   [`exe_identity`]) it answers `yes` and the new agent exits without
//!   starting ([`AcquireError::AlreadyRunning`]). Every launch of Divoom.app
//!   opens the helper anew, and before this each one replaced a perfectly good
//!   agent (pid 97774 -> 84940, 2026-11-23). An incumbent from before this
//!   rule ignores `same` and closes the stream, which reads as "not the
//!   same", so it is still replaced.
//!
//! An incumbent that does not step down within the deadline is not
//! overruled: the new agent refuses to start ([`AcquireError::Incumbent`]),
//! because two status items is the failure this module exists to prevent.

use std::fmt::Write as _;
use std::fs::{File, OpenOptions, TryLockError};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

/// The request a new agent sends the incumbent.
const REPLACE: &str = "replace";
/// The question a new agent asks first: `same <identity>`.
const SAME: &str = "same";
/// How often a waiting agent retries the lock and the incumbent's socket.
const RETRY: Duration = Duration::from_millis(50);

/// Why this agent may not run.
#[derive(Debug)]
pub enum AcquireError {
    /// The run directory, the lock file or the socket failed.
    Io(std::io::Error),
    /// Another agent holds the lock and did not step down within this long.
    Incumbent(Duration),
    /// The running agent is this same build: reuse it, start nothing.
    AlreadyRunning,
}

impl std::fmt::Display for AcquireError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(e) => write!(f, "the single-instance lock failed: {e}"),
            Self::Incumbent(d) => write!(
                f,
                "another divoom-menubar holds the lock and did not step down within {} ms",
                d.as_millis()
            ),
            Self::AlreadyRunning => write!(f, "the same divoom-menubar is already running"),
        }
    }
}

impl From<std::io::Error> for AcquireError {
    fn from(e: std::io::Error) -> Self {
        Self::Io(e)
    }
}

/// The lock and the listening socket of the ONE running agent. Keep it alive
/// for the life of the process: dropping it is what lets a successor in.
pub struct Instance {
    lock: File,
    listener: UnixListener,
    identity: String,
}

/// What makes two launches "the same agent": the binary file (canonical path,
/// size, modification time), the arguments and the environment the agent
/// relaunches the GUI with. Hex-encoded, so a path holding a space or a
/// newline cannot break the one-line protocol. When the binary cannot be
/// read the identity is unique to this process, so a failure never matches
/// another failure.
pub fn exe_identity(exe: &Path, args: &[String], env: &[(&str, Option<String>)]) -> String {
    let file = std::fs::canonicalize(exe).and_then(|p| {
        let m = std::fs::metadata(&p)?;
        let mtime = m
            .modified()?
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(std::io::Error::other)?;
        Ok(format!("{}|{}|{}", p.display(), m.len(), mtime.as_nanos()))
    });
    let file = file.unwrap_or_else(|e| {
        use std::sync::atomic::{AtomicU64, Ordering};
        static N: AtomicU64 = AtomicU64::new(0);
        format!(
            "unreadable:{e}:{}:{}",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed)
        )
    });
    let mut raw = file;
    for a in args {
        raw.push('\0');
        raw.push_str(a);
    }
    for (k, v) in env {
        raw.push('\0');
        raw.push_str(k);
        raw.push('=');
        raw.push_str(v.as_deref().unwrap_or("\u{1}unset"));
    }
    raw.bytes().fold(String::new(), |mut hex, b| {
        let _ = write!(hex, "{b:02x}");
        hex
    })
}

/// The lock file and the socket, in `dir`.
fn paths(dir: &Path) -> (PathBuf, PathBuf) {
    (
        dir.join("divoom-menubar.lock"),
        dir.join("divoom-menubar.sock"),
    )
}

/// Become the one agent: take the lock; when another agent holds it, reuse it
/// if it is the same build (`identity`), else ask it to step down and wait up
/// to `yield_within` for it to go.
///
/// # Errors
/// [`AcquireError::AlreadyRunning`] when the incumbent is this same build;
/// [`AcquireError::Incumbent`] when another agent keeps the lock past the
/// deadline; [`AcquireError::Io`] when the run directory or socket fails.
pub fn acquire(
    dir: &Path,
    yield_within: Duration,
    identity: &str,
) -> Result<Instance, AcquireError> {
    std::fs::create_dir_all(dir)?;
    let (lock_path, sock_path) = paths(dir);
    let lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(&lock_path)?;
    let deadline = Instant::now() + yield_within;
    let mut asked = false;
    loop {
        match lock.try_lock() {
            Ok(()) => break,
            Err(TryLockError::Error(e)) => return Err(e.into()),
            Err(TryLockError::WouldBlock) => {}
        }
        // The incumbent may hold the lock a moment before its socket is up,
        // so the request is retried until it is delivered once.
        if !asked {
            match ask_incumbent(&sock_path, identity) {
                Ask::Unreached => {}
                Ask::Same => return Err(AcquireError::AlreadyRunning),
                Ask::SteppingDown => asked = true,
            }
        }
        if Instant::now() >= deadline {
            return Err(AcquireError::Incumbent(yield_within));
        }
        std::thread::sleep(RETRY);
    }
    // The lock is ours, so any socket file left is a dead holder's.
    match std::fs::remove_file(&sock_path) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(e.into()),
    }
    let listener = UnixListener::bind(&sock_path)?;
    Ok(Instance {
        lock,
        listener,
        identity: identity.to_owned(),
    })
}

/// What the incumbent said.
enum Ask {
    /// Its socket is not up (yet), or it did not acknowledge.
    Unreached,
    /// It is this same build: reuse it.
    Same,
    /// It agreed to step down.
    SteppingDown,
}

/// Ask `same <identity>`; anything but `yes` (a `no`, an old incumbent's
/// silence, a timeout) falls through to `replace` on a fresh connection.
fn ask_incumbent(sock_path: &Path, identity: &str) -> Ask {
    let Ok(mut stream) = UnixStream::connect(sock_path) else {
        return Ask::Unreached;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
    if writeln!(stream, "{SAME} {identity}").is_ok() {
        let mut answer = String::new();
        if BufReader::new(stream).read_line(&mut answer).is_ok() && answer.trim() == "yes" {
            return Ask::Same;
        }
    }
    if ask_to_step_down(sock_path) {
        Ask::SteppingDown
    } else {
        Ask::Unreached
    }
}

/// Deliver `replace` to the incumbent and wait for its acknowledgement.
fn ask_to_step_down(sock_path: &Path) -> bool {
    let Ok(mut stream) = UnixStream::connect(sock_path) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
    if writeln!(stream, "{REPLACE}").is_err() {
        return false;
    }
    let mut ack = String::new();
    BufReader::new(stream).read_line(&mut ack).is_ok() && ack.trim() == "ok"
}

impl Instance {
    /// Answer successors on a background thread: `same <identity>` gets
    /// `yes` while this agent is that build and has not been asked to step
    /// down, else `no`; on `replace`, acknowledge and call `step_down`, which
    /// must make this process exit. The lock is held until then, so the
    /// successor cannot start early.
    pub fn serve(self, step_down: impl Fn() + Send + 'static) {
        std::thread::spawn(move || {
            let Self {
                lock,
                listener,
                identity,
            } = self;
            let mut stepping_down = false;
            for stream in listener.incoming() {
                let Ok(mut stream) = stream else { continue };
                let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
                let mut line = String::new();
                let mut reader = BufReader::new(&stream);
                if reader.read_line(&mut line).is_err() {
                    continue;
                }
                let line = line.trim();
                if let Some(theirs) = line.strip_prefix(SAME).map(str::trim) {
                    // An agent on its way out is never "reused": the asker
                    // would exit and leave no agent at all.
                    let same = !stepping_down && theirs == identity;
                    let _ = writeln!(stream, "{}", if same { "yes" } else { "no" });
                    continue;
                }
                if line != REPLACE {
                    continue;
                }
                let _ = writeln!(stream, "ok");
                stepping_down = true;
                step_down();
            }
            drop(lock);
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;

    /// A private run directory per test, removed when the test ends.
    struct Dir(PathBuf);
    impl Dir {
        fn path(&self) -> &Path {
            &self.0
        }
    }
    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }
    fn dir() -> Dir {
        use std::sync::atomic::{AtomicUsize, Ordering};
        static N: AtomicUsize = AtomicUsize::new(0);
        // /tmp, not $TMPDIR: a unix socket path must fit in 104 bytes.
        let p = PathBuf::from(format!(
            "/tmp/mbsi-{}-{}",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed)
        ));
        let _ = std::fs::remove_dir_all(&p);
        Dir(p)
    }

    /// The rule itself: while one agent holds the instance, a second cannot
    /// start -- it is refused, not run beside it.
    #[test]
    fn a_second_agent_is_refused_while_the_first_will_not_step_down() {
        let d = dir();
        let first = acquire(d.path(), Duration::from_millis(200), "a").expect("first");
        // `first` never serves, so it never steps down.
        match acquire(d.path(), Duration::from_millis(300), "b") {
            Err(AcquireError::Incumbent(_)) => {}
            Ok(_) => panic!("two agents held the instance at once"),
            Err(e) => panic!("expected Incumbent, got {e}"),
        }
        drop(first);
    }

    /// A relaunch REPLACES the agent: the incumbent is asked to step down, and
    /// the successor runs once it has gone -- never alongside it.
    #[test]
    fn a_new_agent_replaces_the_incumbent() {
        let d = dir();
        let first = acquire(d.path(), Duration::from_millis(200), "a").expect("first");
        let (asked_tx, asked_rx) = mpsc::channel::<()>();
        let (gone_tx, gone_rx) = mpsc::channel::<()>();
        // Stand-in for the incumbent's process: it holds the instance until
        // it is told to step down, then "exits" (drops it).
        let holder = std::thread::spawn(move || {
            let (stop_tx, stop_rx) = mpsc::channel::<()>();
            // serve() owns the lock; to model the process exiting, the test
            // keeps a second handle it can drop. A real agent exits instead.
            let lock = first.lock.try_clone().expect("clone lock");
            first.serve(move || {
                let _ = stop_tx.send(());
            });
            stop_rx.recv().expect("asked");
            asked_tx.send(()).expect("report");
            lock.unlock().expect("unlock");
            gone_tx.send(()).expect("report");
        });
        let second = acquire(d.path(), Duration::from_secs(3), "b")
            .expect("a different build replaces first");
        asked_rx
            .recv_timeout(Duration::from_secs(1))
            .expect("the incumbent was asked to step down");
        gone_rx
            .recv_timeout(Duration::from_secs(1))
            .expect("the incumbent went before the successor ran");
        holder.join().expect("holder");
        drop(second);
    }

    /// A socket file left by a dead agent does not block the next one.
    #[test]
    fn a_dead_agents_socket_does_not_block_the_next() {
        let d = dir();
        std::fs::create_dir_all(d.path()).expect("run dir");
        let (_, sock) = paths(d.path());
        drop(UnixListener::bind(&sock).expect("stale socket"));
        assert!(sock.exists(), "the stale socket file is in place");
        let inst = acquire(d.path(), Duration::from_millis(300), "a")
            .expect("acquire over a stale socket");
        drop(inst);
    }

    /// DV.MENUBARREPLACE: a second launch of the SAME build reuses the running
    /// agent -- it is told so and starts nothing, and the incumbent is never
    /// asked to step down (each Divoom.app launch used to replace it).
    #[test]
    fn a_second_launch_of_the_same_build_reuses_the_incumbent() {
        let d = dir();
        let first = acquire(d.path(), Duration::from_millis(200), "same-build").expect("first");
        let (asked_tx, asked_rx) = mpsc::channel::<()>();
        first.serve(move || {
            let _ = asked_tx.send(());
        });
        match acquire(d.path(), Duration::from_secs(2), "same-build") {
            Err(AcquireError::AlreadyRunning) => {}
            Ok(_) => panic!("the second launch took the instance"),
            Err(e) => panic!("expected AlreadyRunning, got {e}"),
        }
        assert!(
            asked_rx.recv_timeout(Duration::from_millis(300)).is_err(),
            "the running agent was asked to step down for its own twin"
        );
    }

    /// An agent already asked to step down answers `no` to `same`, so a
    /// third launch never "reuses" an agent that is on its way out.
    #[test]
    fn an_agent_stepping_down_is_not_reused() {
        let d = dir();
        let first = acquire(d.path(), Duration::from_millis(200), "x").expect("first");
        let (_, sock) = paths(d.path());
        first.serve(|| {});
        assert!(
            ask_to_step_down(&sock),
            "the incumbent acknowledges replace"
        );
        let mut s = UnixStream::connect(&sock).expect("connect");
        writeln!(s, "{SAME} x").expect("ask");
        let mut answer = String::new();
        BufReader::new(s).read_line(&mut answer).expect("answer");
        assert_eq!(answer.trim(), "no");
    }

    /// An incumbent from before the `same` question (it knows only
    /// `replace` and drops anything else) is still replaced.
    #[test]
    fn an_old_incumbent_that_ignores_same_is_still_replaced() {
        let d = dir();
        std::fs::create_dir_all(d.path()).expect("run dir");
        let (lock_path, sock) = paths(d.path());
        let lock = OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(&lock_path)
            .expect("lock file");
        lock.try_lock().expect("old incumbent holds the lock");
        let listener = UnixListener::bind(&sock).expect("old socket");
        let old = std::thread::spawn(move || {
            for stream in listener.incoming() {
                let Ok(mut stream) = stream else { continue };
                let mut line = String::new();
                if BufReader::new(&stream).read_line(&mut line).is_err() || line.trim() != REPLACE {
                    continue;
                }
                let _ = writeln!(stream, "ok");
                lock.unlock().expect("unlock");
                return;
            }
        });
        let new = acquire(d.path(), Duration::from_secs(3), "new").expect("replaces the old agent");
        old.join().expect("old incumbent");
        drop(new);
    }

    /// The identity: one binary file reads the same twice; a rewritten file
    /// (a reinstall), other arguments or another relaunch environment read
    /// differently; an unreadable binary matches nothing, not even itself.
    #[test]
    fn exe_identity_tells_builds_apart() {
        let d = dir();
        std::fs::create_dir_all(d.path()).expect("dir");
        let exe = d.path().join("bin with space\nand newline");
        std::fs::write(&exe, b"v1").expect("write");
        let env = [("DIVOOM_GUI_PYTHON", Some("/p".to_owned()))];
        let one = exe_identity(&exe, &[], &env);
        assert_eq!(one, exe_identity(&exe, &[], &env));
        assert!(
            one.bytes().all(|b| b.is_ascii_hexdigit()),
            "one protocol token"
        );
        assert_ne!(one, exe_identity(&exe, &["--x".to_owned()], &env));
        assert_ne!(one, exe_identity(&exe, &[], &[("DIVOOM_GUI_PYTHON", None)]));
        std::thread::sleep(Duration::from_millis(20));
        std::fs::write(&exe, b"v2-longer").expect("reinstall");
        assert_ne!(one, exe_identity(&exe, &[], &env));
        let gone = d.path().join("missing");
        assert_ne!(
            exe_identity(&gone, &[], &env),
            exe_identity(&gone, &[], &env)
        );
    }
}
