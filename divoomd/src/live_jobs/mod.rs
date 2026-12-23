use crate::wire::WireNarrow as _;
use serde_json::Value;
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, Weak};
use std::time::Duration;

use crate::daemon::{Daemon, DeviceTransport};

#[cfg(target_os = "macos")]
mod battery;
/// Off macOS nothing reads a battery, and the widget says so.
#[cfg(not(target_os = "macos"))]
mod battery {
    pub(crate) const fn percent() -> Option<u8> {
        None
    }
}
mod coordinator;
pub mod font;
#[cfg(test)]
mod font_band_tests;
mod frame;
#[cfg(test)]
mod frame_link_tests;
mod health;
/// macOS-only: it reads now-playing through the `nowplaying` crate, which is
/// itself a macOS-only dependency of this crate (MediaRemote does not exist
/// elsewhere). Gating the MODULE rather than sprinkling cfgs inside it keeps
/// the Linux build honest — R67 briefly broke it by leaving the call sites
/// unguarded after the macOS-only helpers were introduced.
#[cfg(target_os = "macos")]
mod music_job;
pub mod render;
pub mod sysmon;
pub(crate) mod weather_frame;

pub use coordinator::LiveJobCoordinator;

/// Every live-job kind `LiveJobCoordinator::start` knows (music needs macOS,
/// and says so elsewhere). The MCP tools enumerate these; the coordinator's
/// test holds each to a match arm.
pub const JOB_KINDS: &[&str] = &["sysmon", "stocks", "weather", "music"];
pub(crate) mod interval;
#[cfg(test)]
mod interval_tests;
use frame::{push_live_frame, LiveFrame};
pub use health::{JobHealth, JobState};
#[cfg(target_os = "macos")]
use music_job::run_music;

use render::{render_stock, render_sysmon};

/// One call into the now-playing library, isolated so the macOS-only dependency
/// has a single seam and the job body stays readable.
///
/// R67/C2: this replaces `music::get_current_playing_track` +
/// `music::fetch_album_art_url` — an `AppleScript` sweep over each player
/// followed by an iTunes Search URL guessed from the track name. The guess
/// could not resolve non-album content (`YouTube` Music, podcasts, live sets) and
/// needed a network round trip in order to fail. `MediaRemote` returns the exact
/// image the player is displaying, as bytes.
/// Report a job's state on the bus AND into the coordinator's resync store.
///
/// R67: `JobHealth` emits only on transitions, so a UI subscribing after a job
/// starts sees nothing. `live_job_list` answers that, but only if the state is
/// stored — and storing it at each call site separately is how the two would
/// drift. One helper does both halves.
async fn report_health(
    daemon: &Daemon,
    health: Option<&health::JobHealth>,
    mac: &str,
    kind: &str,
    state: health::JobState,
) {
    let Some(h) = health else { return };
    h.report(&state);
    if let Some(snapshot) = h.snapshot() {
        daemon.live_jobs.record_health(mac, kind, snapshot).await;
    }
}

/// Blocking: it spawns `/usr/bin/perl` and waits up to 8s. Callers on the async
/// runtime MUST go through `now_playing_track_async`, or a slow helper stalls
/// every other task on the executor — including the BLE command queue.
#[cfg(target_os = "macos")]
fn now_playing_track() -> Result<Option<nowplaying::Track>, String> {
    nowplaying::current_track()
}

/// The async-safe wrapper: runs the blocking query on the blocking pool.
#[cfg(target_os = "macos")]
async fn now_playing_track_async() -> Result<Option<nowplaying::Track>, String> {
    tokio::task::spawn_blocking(now_playing_track)
        .await
        .map_err(|e| format!("now-playing task failed: {e}"))?
}

// --- Device Helpers ---

/// Why a live frame did not land.
///
/// The two are different facts: a frame the daemon could not BUILD is the
/// daemon's problem, and a frame whose COMMAND could not be sent means the
/// panel's link is gone (P2.8) -- which the caller has to act on, because a
/// panel that is gone must stop reading as connected.
#[derive(Debug)]
pub(crate) enum PushFailure {
    /// The command could not be sent: the link is gone.
    Link(String),
    /// The frame could not be built, or this panel cannot take one (a LAN
    /// panel has no frame protocol). The job keeps running and keeps saying
    /// so; the reason is not carried, because nothing reads it and a live
    /// widget that cannot be pushed is the job's own business, not a link
    /// event.
    Other,
    /// The fence dropped the frame when its turn came: its job was stopped,
    /// or its link replaced, while it waited. Nothing was sent, so nothing
    /// may be recorded as shown -- and it is not a link failure either.
    Fenced,
}

/// Push one already-decoded RGB frame to a device.
///
/// No `daemon` parameter any more: it existed only to reach the encoder, and
/// the encoder is a free function now. A parameter that exists to reach a
/// singleton is a dependency the caller cannot see.
pub(crate) async fn push_rgb_to_device(
    dev: &DeviceTransport,
    rgb: &[u8],
    w: i32,
    h: i32,
    time_ms: u16,
) -> Result<(), PushFailure> {
    if let DeviceTransport::Lan(_) = dev {
        return Err(PushFailure::Other);
    }

    let blob = crate::image_encode::encode_animation_frame(rgb, w, h, time_ms)
        .map_err(|_why| PushFailure::Other)?;

    dev.send_command(0x45, &[0x05, 0, 0, 0, 0, 0, 0, 0, 0, 0], false)
        .await
        .map_err(|e| PushFailure::Link(format!("show_design failed: {e}")))?;

    dev.stream_animation_8b(&blob)
        .await
        .map(|_| ())
        .map_err(|e| PushFailure::Link(format!("stream_8b failed: {e}")))
}

async fn get_device_transport(daemon: &Daemon, mac: &str) -> Option<Arc<DeviceTransport>> {
    daemon.fleet.get(mac).await?.transport().await
}

// --- Live Widgets Loops ---

async fn run_sysmon(
    daemon_weak: Weak<Daemon>,
    mac: String,
    params: Value,
    normal_interval: Duration,
    alive: Arc<AtomicBool>,
) {
    const JOB_KIND: &str = "sysmon";
    let size = params
        .get("size")
        .and_then(serde_json::Value::as_u64)
        .unwrap_or(16)
        .dword();
    let mut sys = sysinfo::System::new_all();

    // R67/C4: a job with no device used to push nothing, say nothing, and
    // sleep its full interval. It now reports its state on every change and
    // re-checks briskly while waiting.
    let health = daemon_weak
        .upgrade()
        .map(|d| health::JobHealth::new("sysmon", &mac, d.tx.clone()));

    loop {
        let Some(daemon) = daemon_weak.upgrade() else {
            break;
        };
        let connected = get_device_transport(&daemon, &mac).await.is_some();
        report_health(
            &daemon,
            health.as_ref(),
            &mac,
            JOB_KIND,
            if connected {
                health::JobState::Running
            } else {
                health::JobState::WaitingForDevice
            },
        )
        .await;

        sys.refresh_cpu_all();
        sys.refresh_memory();

        // Shared with the one-shot `sysmon` request, so the GUI's preview tile
        // and this device frame cannot disagree -- see `live_jobs::sysmon`.
        let s = sysmon::sample(&sys);
        let rgb = render_sysmon(s.cpu, s.mem, s.battery, size);

        if connected {
            let _ = push_live_frame(
                &daemon,
                &mac,
                JOB_KIND,
                &alive,
                LiveFrame {
                    rgb,
                    w: i32::try_from(size).expect("panel edge fits i32"),
                    h: i32::try_from(size).expect("panel edge fits i32"),
                    time_ms: 100,
                },
            )
            .await;
        }

        let nap = if connected {
            normal_interval
        } else {
            health::wait_interval(normal_interval)
        };
        tokio::time::sleep(nap).await;
    }
}

async fn run_stocks(daemon_weak: Weak<Daemon>, mac: String, params: Value, alive: Arc<AtomicBool>) {
    const JOB_KIND: &str = "stocks";
    let symbol = params
        .get("symbol")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    if symbol.is_empty() {
        return;
    }
    let size = params
        .get("size")
        .and_then(serde_json::Value::as_u64)
        .unwrap_or(16)
        .dword();
    let client = reqwest::Client::builder()
        .user_agent("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36")
        .build()
        .unwrap_or_default();

    // R67/C4: a job with no device used to push nothing, say nothing, and
    // sleep its full interval. It now reports its state on every change and
    // re-checks briskly while waiting.
    let health = daemon_weak
        .upgrade()
        .map(|d| health::JobHealth::new("stocks", &mac, d.tx.clone()));
    let normal_interval = Duration::from_secs(15);

    loop {
        let Some(daemon) = daemon_weak.upgrade() else {
            break;
        };
        let connected = get_device_transport(&daemon, &mac).await.is_some();
        report_health(
            &daemon,
            health.as_ref(),
            &mac,
            JOB_KIND,
            if connected {
                health::JobState::Running
            } else {
                health::JobState::WaitingForDevice
            },
        )
        .await;

        // ONE quote fetcher, shared with the `render_widget` one-shot
        // (crate::render_widget::fetch_quote). This was inline here; adding a
        // second copy for the preview would have re-created, in Rust, the very
        // split R70 is removing from the GUI.
        if let Ok(quote) = crate::render_widget::fetch_quote(&client, &symbol).await {
            let rgb = render_stock(&symbol, quote.price, quote.change, size);

            if connected {
                let _ = push_live_frame(
                    &daemon,
                    &mac,
                    JOB_KIND,
                    &alive,
                    LiveFrame {
                        rgb,
                        w: i32::try_from(size).expect("panel edge fits i32"),
                        h: i32::try_from(size).expect("panel edge fits i32"),
                        time_ms: 100,
                    },
                )
                .await;
            }
        }

        let nap = if connected {
            normal_interval
        } else {
            health::wait_interval(normal_interval)
        };
        tokio::time::sleep(nap).await;
    }
}

/// Draw one weather reading and push it to `mac` as a live frame (P3.3).
///
/// The same pixels `render_widget {kind: "weather"}` previews, into the Design
/// channel through the fence every live widget shares. It replaced a sequence
/// that drove the panel's OWN clock face (a `ClockPacket` with its weather
/// panel on, then the 0x5F temperature): that face cycles clock -> temperature
/// by itself and draws differently per model, so weather was the one widget
/// whose look we did not own. Split from `run_weather` so a test can watch the
/// bytes without reaching wttr.in.
pub(crate) async fn push_weather(
    daemon: &Arc<Daemon>,
    mac: &str,
    alive: &Arc<AtomicBool>,
    info: &crate::weather::WeatherInfo,
    size: u32,
) -> bool {
    let edge = i32::try_from(size).expect("panel edge fits i32");
    push_live_frame(
        daemon,
        mac,
        "weather",
        alive,
        LiveFrame {
            rgb: weather_frame::render_weather(info.temperature_c, info.weather, size),
            w: edge,
            h: edge,
            time_ms: 100,
        },
    )
    .await
}

async fn run_weather(
    daemon_weak: Weak<Daemon>,
    mac: String,
    params: Value,
    alive: Arc<AtomicBool>,
) {
    const JOB_KIND: &str = "weather";
    let location = params
        .get("location")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let size = sysmon::clamp_size(
        params
            .get("size")
            .and_then(serde_json::Value::as_u64)
            .unwrap_or(16),
    );
    let client = reqwest::Client::new();

    // R67/C4: a job with no device used to push nothing, say nothing, and
    // sleep its full interval. It now reports its state on every change and
    // re-checks briskly while waiting.
    let health = daemon_weak
        .upgrade()
        .map(|d| health::JobHealth::new("weather", &mac, d.tx.clone()));
    let normal_interval = Duration::from_mins(15);

    loop {
        let Some(daemon) = daemon_weak.upgrade() else {
            break;
        };
        let connected = get_device_transport(&daemon, &mac).await.is_some();
        report_health(
            &daemon,
            health.as_ref(),
            &mac,
            JOB_KIND,
            if connected {
                health::JobState::Running
            } else {
                health::JobState::WaitingForDevice
            },
        )
        .await;

        // R67/C2: the fetch and the WMO mapping used to be inline here, a
        // second copy of divoom_lib/weather_provider.py. They now live in
        // crate::weather, which a parity gate compares against the Python side.
        match crate::weather::fetch(&client, &location).await {
            Err(e) => {
                report_health(
                    &daemon,
                    health.as_ref(),
                    &mac,
                    JOB_KIND,
                    health::JobState::Failed(e),
                )
                .await;
            }
            Ok(info) => {
                if connected {
                    let _ = push_weather(&daemon, &mac, &alive, &info, size).await;
                }
            }
        }

        let nap = if connected {
            normal_interval
        } else {
            health::wait_interval(normal_interval)
        };
        tokio::time::sleep(nap).await;
    }
}
