//! SPP transport — connects to classic Divoom Bluetooth devices (e.g. Tivoo-Max, older Ditoo)
//! via the `spp_bridge.py` python/IOBluetooth co-process.

use crate::wire::WireNarrow as _;
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::Duration;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt};
use tokio::sync::{mpsc, oneshot, Mutex};

use crate::autoprobe::Protocol;
use crate::response::{self, Frame};

/// How long a bridge has to say what became of the connection.
const CONNECT_LIMIT: Duration = Duration::from_secs(12);

/// The bridge's word on the connection: made, or why not.
type Word = Result<(), String>;

/// Waits for the bridge's word. Its output can end without one, which drops the
/// sender: then `exit`, how the bridge itself ended, is the answer. All of it is
/// inside one `limit`, since a bridge can close its output and live on.
async fn await_word(
    word: oneshot::Receiver<Word>,
    exit: impl std::future::Future<Output = std::io::Result<std::process::ExitStatus>>,
    limit: Duration,
) -> Result<(), String> {
    let said = async {
        match word.await {
            Ok(said) => said,
            Err(_) => Err(match exit.await {
                Ok(status) => format!("the bridge ended before it connected ({status})"),
                Err(why) => format!("the bridge ended before it connected ({why})"),
            }),
        }
    };
    match tokio::time::timeout(limit, said).await {
        Ok(said) => said.map_err(|why| format!("SPP connection failed: {why}")),
        Err(_) => Err("SPP connection timeout".to_string()),
    }
}

pub struct SppTransport {
    child_stdin: Arc<Mutex<tokio::process::ChildStdin>>,
    rx: Arc<Mutex<mpsc::Receiver<Frame>>>,
    device_name: std::sync::Mutex<Option<String>>,
    protocol: std::sync::Mutex<Protocol>,
}

impl SppTransport {
    /// # Errors
    ///
    /// From the BLE stack below: the adapter is gone, the peripheral is not
    /// connected, or the write did not complete.
    ///
    /// # Panics
    ///
    /// If the bridge path is not valid UTF-8, which on the platforms this
    /// builds for it always is.
    pub async fn connect(
        mac: &str,
        device_name: Option<&str>,
        kind: Option<&str>,
    ) -> Result<Self, Box<dyn std::error::Error + Send + Sync>> {
        let python = std::env::var("DIVOOM_PYTHON").unwrap_or_else(|_| "python3".to_string());

        // Find spp_bridge.py by searching UP for the dir containing
        // divoom_client/, not by counting parents — the count changed when R66
        // made this a workspace crate (target/ moved to the repo root).
        let root = crate::paths::find_root_containing("divoom_client")
            .ok_or("could not locate divoom_client/ from the running binary")?;
        let bridge_path = root.join("divoom_client").join("spp_bridge.py");

        let mut cmd = tokio::process::Command::new(python);
        cmd.args([bridge_path.to_str().unwrap(), "--mac", mac]);
        if let Some(n) = device_name {
            cmd.args(["--name", n]);
        }
        if let Some(k) = kind {
            cmd.args(["--kind", k]);
        }
        Self::over(cmd, device_name).await
    }

    /// The link over the bridge that `cmd` starts. Its own function so that a
    /// test hands in a bridge of its own: `DIVOOM_PYTHON` is the whole process's.
    async fn over(
        mut cmd: tokio::process::Command,
        device_name: Option<&str>,
    ) -> Result<Self, Box<dyn std::error::Error + Send + Sync>> {
        cmd.stdin(std::process::Stdio::piped());
        cmd.stdout(std::process::Stdio::piped());
        cmd.stderr(std::process::Stdio::inherit());

        let mut child = cmd.spawn()?;
        let stdin = child
            .stdin
            .take()
            .ok_or("failed to open stdin of spp_bridge")?;
        let stdout = child
            .stdout
            .take()
            .ok_or("failed to open stdout of spp_bridge")?;

        let (tx, rx) = mpsc::channel::<Frame>(256);
        let (say, word) = oneshot::channel::<Word>();
        tokio::spawn(async move {
            // The first word is the connection's. The loop's end drops what is
            // unsaid, and after "connected" it closes `tx`: a lost connection.
            let mut say = Some(say);
            let mut reader = tokio::io::BufReader::new(stdout).lines();
            while let Ok(Some(line)) = reader.next_line().await {
                if let Ok(val) = serde_json::from_str::<Value>(&line) {
                    let ty = val.get("type").and_then(|v| v.as_str()).unwrap_or("");
                    if ty == "connected" {
                        let _ = say.take().map(|say| say.send(Ok(())));
                    } else if ty == "disconnected" {
                        let err = val
                            .get("error")
                            .and_then(|v| v.as_str())
                            .unwrap_or("disconnected");
                        let _ = say.take().map(|say| say.send(Err(err.to_string())));
                        break;
                    } else if ty == "notification" {
                        let cmd_id = val
                            .get("command_id")
                            .and_then(serde_json::Value::as_u64)
                            .unwrap_or(0)
                            .byte();
                        let payload: Vec<u8> = val
                            .get("payload")
                            .and_then(|v| serde_json::from_value(v.clone()).ok())
                            .unwrap_or_default();
                        let _ = tx
                            .send(Frame {
                                command_id: cmd_id,
                                payload,
                            })
                            .await;
                    }
                }
            }
        });

        if let Err(why) = await_word(word, child.wait(), CONNECT_LIMIT).await {
            let _ = child.kill().await;
            return Err(why.into());
        }

        // Auto-run probe to set correct framing (SPP defaults to Basic but can be IosLe)
        let transport = Self {
            child_stdin: Arc::new(Mutex::new(stdin)),
            rx: Arc::new(Mutex::new(rx)),
            device_name: std::sync::Mutex::new(device_name.map(std::string::ToString::to_string)),
            protocol: std::sync::Mutex::new(Protocol::Basic),
        };

        Ok(transport)
    }

    /// # Panics
    ///
    /// If the mutex guarding this value is poisoned -- another thread panicked
    /// while holding it, so the value cannot be trusted.
    pub fn device_name(&self) -> Option<String> {
        self.device_name.lock().unwrap().clone()
    }

    /// # Panics
    ///
    /// If the mutex guarding this value is poisoned -- another thread panicked
    /// while holding it, so the value cannot be trusted.
    pub fn set_cached_device_name(&self, name: String) {
        *self.device_name.lock().unwrap() = Some(name);
    }

    /// # Errors
    ///
    /// From the BLE stack below: the adapter is gone, the peripheral is not
    /// connected, or the write did not complete.
    pub async fn disconnect(&self) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
        // The lock serialises whole messages across write+flush; it is
        // released here, before the return, with nothing yielding between.
        let msg = json!({"command": "disconnect"});
        let mut stdin = self.child_stdin.lock().await;
        let _ = stdin.write_all(format!("{msg}\n").as_bytes()).await;
        let _ = stdin.flush().await;
        drop(stdin);
        Ok(())
    }

    /// # Errors
    ///
    /// When the write cannot be completed: the peripheral is gone, the
    /// characteristic is missing, or the write times out. A timeout is reported
    /// as unreachable rather than as a protocol error, because that is what it
    /// means here.
    ///
    /// # Panics
    ///
    /// If a mutex guarding the shared state is poisoned -- another thread
    /// panicked while holding it.
    pub async fn send_command(
        &self,
        command_id: u8,
        args: &[u8],
        _write_with_response: bool,
    ) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
        // Copied out under the lock; the guard is gone before the send.
        let protocol = *self.protocol.lock().unwrap();

        // The daemon frames, not the bridge: the bridge writes bytes, and the
        // encoder is this crate's, shared with the BLE path. See
        // `spp_bridge_protocol` for why that moved and what it deleted.
        let line = crate::spp_bridge_protocol::write_command_line(command_id, args, protocol)
            .map_err(|why| -> Box<dyn std::error::Error + Send + Sync> {
                format!("framing {command_id:#04x} for {protocol:?} failed: {why}").into()
            })?;

        // As above: the lock covers write+flush, released before the return.
        let mut stdin = self.child_stdin.lock().await;
        stdin.write_all(line.as_bytes()).await?;
        stdin.flush().await?;
        drop(stdin);
        Ok(())
    }

    pub async fn wait_for_response(&self, command_id: u8, timeout: Duration) -> Option<Vec<u8>> {
        let mut rx = self.rx.lock().await;
        response::wait_for_response(&mut rx, command_id, timeout).await
    }

    pub async fn wait_for_any_response(
        &self,
        command_ids: &[u8],
        timeout: Duration,
    ) -> Option<(u8, Vec<u8>)> {
        let deadline = tokio::time::Instant::now() + timeout;
        loop {
            let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
            if remaining.is_zero() {
                return None;
            }
            let frame = {
                let mut rx = self.rx.lock().await;
                match tokio::time::timeout(remaining, rx.recv()).await {
                    Ok(Some(f)) => f,
                    _ => return None,
                }
            };
            if command_ids.contains(&frame.command_id) {
                return Some((frame.command_id, frame.payload));
            }
        }
    }

    /// The write and the wait are ONE outcome (P2.8): a write that failed
    /// means the port is gone, and it must not come back as "no answer".
    pub async fn send_command_and_wait(
        &self,
        command_id: u8,
        args: &[u8],
        timeout: Duration,
    ) -> crate::transport::Read {
        let _ = self
            .wait_for_response(command_id, Duration::from_millis(1))
            .await; // drain
        if let Err(e) = self.send_command(command_id, args, true).await {
            return crate::transport::Read::LinkFailed(e.to_string());
        }
        self.wait_for_response(command_id, timeout).await.map_or(
            crate::transport::Read::Silent,
            crate::transport::Read::Answered,
        )
    }

    /// # Errors
    ///
    /// When any chunk of the transfer fails to write, or the device stops
    /// acknowledging mid-stream.
    ///
    /// # Panics
    ///
    /// If a transfer needs more than 65536 chunks — tens of megabytes, while
    /// frames are kilobytes.
    pub async fn stream_animation_8b(
        &self,
        blob: &[u8],
    ) -> Result<bool, Box<dyn std::error::Error + Send + Sync>> {
        const CMD: u8 = 0x8B;
        const CHUNK_SIZE: usize = 256;

        let file_size = blob.len().dword();
        if file_size == 0 {
            return Ok(false);
        }

        // Phase 1: START — [CW=0, file_size:4 LE]
        let mut start_args = Vec::with_capacity(5);
        start_args.push(0u8);
        start_args.extend_from_slice(&file_size.to_le_bytes());
        self.send_command(CMD, &start_args, true).await?;

        // Wait for device "ready" ACK
        let mut rx = self.rx.lock().await;
        let deadline = std::time::Instant::now() + Duration::from_millis(2000);
        let mut ready = false;
        loop {
            let remaining = deadline.saturating_duration_since(std::time::Instant::now());
            if remaining.is_zero() {
                break;
            }
            match tokio::time::timeout(remaining, rx.recv()).await {
                Ok(Some(frame)) if frame.command_id == CMD => {
                    if frame.payload.first() == Some(&0) {
                        ready = true;
                        break;
                    }
                }
                _ => break,
            }
        }
        if !ready {
            tokio::time::sleep(Duration::from_millis(500)).await;
        }

        // Phase 2: Chunks stream
        let mut chunk_idx = 0;
        let mut offset = 0;
        while offset < blob.len() {
            let chunk_len = std::cmp::min(CHUNK_SIZE, blob.len() - offset);
            let mut chunk_args = Vec::with_capacity(7 + chunk_len);
            chunk_args.push(1u8); // CW=1
            chunk_args.extend_from_slice(&file_size.to_le_bytes());
            chunk_args.extend_from_slice(
                &u16::try_from(chunk_idx)
                    .expect("fewer than 65536 chunks per transfer")
                    .to_le_bytes(),
            );
            chunk_args.extend_from_slice(&blob[offset..offset + chunk_len]);
            if chunk_len < CHUNK_SIZE {
                chunk_args.resize(7 + CHUNK_SIZE, 0u8);
            }

            self.send_command(CMD, &chunk_args, false).await?;
            offset += CHUNK_SIZE;
            chunk_idx += 1;
            tokio::time::sleep(Duration::from_millis(8)).await;
        }

        // Phase 3: Retransmit listen
        let loop_deadline = std::time::Instant::now() + Duration::from_secs(15);
        loop {
            let remaining = loop_deadline.saturating_duration_since(std::time::Instant::now());
            if remaining.is_zero() {
                break;
            }
            match tokio::time::timeout(Duration::from_millis(1000), rx.recv()).await {
                Ok(Some(frame)) if frame.command_id == CMD => {
                    if frame.payload.len() >= 3 && frame.payload[0] == 1 {
                        let idx = (u16::from(frame.payload[2]) << 8) | u16::from(frame.payload[1]);
                        let offset = idx as usize * CHUNK_SIZE;
                        if offset < blob.len() {
                            let chunk_len = std::cmp::min(CHUNK_SIZE, blob.len() - offset);
                            let mut chunk_args = Vec::with_capacity(7 + chunk_len);
                            chunk_args.push(1u8);
                            chunk_args.extend_from_slice(&file_size.to_le_bytes());
                            chunk_args.extend_from_slice(&idx.to_le_bytes());
                            chunk_args.extend_from_slice(&blob[offset..offset + chunk_len]);
                            if chunk_len < CHUNK_SIZE {
                                chunk_args.resize(7 + CHUNK_SIZE, 0u8);
                            }
                            self.send_command(CMD, &chunk_args, false).await?;
                        }
                    }
                }
                Err(_) => {
                    // Silence for 1 s — finished
                    break;
                }
                _ => {}
            }
        }

        Ok(true)
    }
}

#[cfg(test)]
#[path = "spp_tests.rs"]
pub(crate) mod tests;
