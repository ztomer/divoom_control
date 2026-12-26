//! What `connect` says of a bridge that never connects. Each bridge here is a
//! shell script: no Python and no Bluetooth call is part of these.

use super::{await_word, SppTransport, Word, CONNECT_LIMIT};
use tokio::sync::oneshot;

/// The error of a link whose bridge runs `script`.
async fn refusal(script: &str) -> String {
    let mut bridge = tokio::process::Command::new("/bin/sh");
    bridge.args(["-c", script]);
    match SppTransport::over(bridge, None).await {
        Ok(_) => panic!("{script:?} never said it was connected"),
        Err(why) => why.to_string(),
    }
}

#[tokio::test]
async fn a_bridge_that_exits_without_a_word_is_named_by_its_exit_status() {
    assert_eq!(
        refusal("exit 3").await,
        "SPP connection failed: the bridge ended before it connected (exit status: 3)"
    );
}

#[tokio::test]
async fn a_bridge_killed_by_a_signal_is_named_by_the_signal() {
    let why = refusal("kill -KILL $$").await;
    assert!(
        why.starts_with("SPP connection failed: the bridge ended before it connected (signal: 9"),
        "{why}"
    );
}

#[tokio::test]
async fn the_bridges_own_error_wins_over_its_exit_status() {
    let script = r#"echo '{"type":"disconnected","error":"no such panel"}'; exit 1"#;
    assert_eq!(
        refusal(script).await,
        "SPP connection failed: no such panel"
    );
}

/// The link of a bridge that said it was connected and ended.
pub(crate) async fn linked_as(name: &str) -> SppTransport {
    let mut bridge = tokio::process::Command::new("/bin/sh");
    bridge.args(["-c", r#"echo '{"type":"connected","mtu":1}'"#]);
    let link = SppTransport::over(bridge, Some(name)).await;
    link.expect("a link")
}

#[tokio::test]
async fn a_bridge_that_says_connected_is_a_link() {
    let name = linked_as("Tivoo").await.device_name();
    assert_eq!(name.as_deref(), Some("Tivoo"));
}

/// The clock of this test jumps to the next wait, so the limit costs no time.
#[tokio::test(start_paused = true)]
async fn a_bridge_that_closes_its_output_and_lives_on_still_times_out() {
    let (say, word) = oneshot::channel::<Word>();
    drop(say);
    let started = tokio::time::Instant::now();
    let said = await_word(word, std::future::pending(), CONNECT_LIMIT).await;
    assert_eq!(said, Err("SPP connection timeout".to_string()));
    assert_eq!(started.elapsed().as_secs(), CONNECT_LIMIT.as_secs());
}

#[tokio::test]
async fn a_bridge_whose_end_cannot_be_read_says_so() {
    let (say, word) = oneshot::channel::<Word>();
    drop(say);
    let lost = std::future::ready(Err(std::io::Error::other("no such child")));
    assert_eq!(
        await_word(word, lost, CONNECT_LIMIT).await,
        Err(
            "SPP connection failed: the bridge ended before it connected (no such child)"
                .to_string()
        )
    );
}

/// The bridge the parity suite's daemon is given, named the way it is there.
/// `DIVOOM_PYTHON` is the whole process's, so the other movers of a variable wait.
#[tokio::test]
async fn the_program_divoom_python_names_is_the_bridge() {
    let _lock = crate::cloud::TEST_MUTEX
        .get_or_init(|| tokio::sync::Mutex::new(()))
        .lock()
        .await;
    let stand_in = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../tests/support/spp_bridge_stand_in.sh"
    );
    std::env::set_var("DIVOOM_PYTHON", stand_in);
    let link = SppTransport::connect("00:00:00:00:00:01", Some("Tivoo"), Some("tivoo")).await;
    std::env::remove_var("DIVOOM_PYTHON");
    assert_eq!(
        link.err().map(|why| why.to_string()).as_deref(),
        Some("SPP connection failed: the stand-in reaches no panel")
    );
}
