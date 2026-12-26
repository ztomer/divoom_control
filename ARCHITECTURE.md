# Divoom Control Architecture

High-level map of `divoom-control` for humans and AI agents. The lower half
(protocols, transports, framing) describes the **library**; this top half
describes the **system** the library lives inside.

## The system (current as of R66, 2026-08-17)

The shipped `Divoom.app` is a Python GUI driving two native Rust binaries:

```
divoomd/          THE DAEMON (Rust). Single owner of the device connection;
                  serves an NDJSON command/event protocol over a Unix socket and
                  optionally TCP; on macOS also does notification monitoring.
                  macOS + Linux. This is the runtime core.
divoom-menubar/   The menu-bar/tray agent (Rust, winit + tray-icon). A daemon
                  client. macOS. Bundled in the shipped .app.
divoom_lib/       Protocol core (framing PARSING, models, transport interface,
                  auth) + CLI + MCP + weather. The direct-to-device
                  library is examples/divoom_legacy/ (retired 2026-09-14).
                  The device bitmap font (divoom_lib/fonts/, R28) lives here.
                  Framing is the daemon's job now (divoomd::framing) — the C
                  library and the Python encoders went with it (L4). No
                  host/OS/GUI deps beyond bleak. macOS + Linux.
divoom_client/    Daemon CLIENT library (Python) — spawn/find/talk to divoomd.
                  DaemonClient, DaemonDeviceProxy, ensure_daemon, the NDJSON wire
                  protocol, and the macOS notification plumbing. Named
                  divoom_daemon/ until R66; it has held no daemon since the
                  Python server was archived 2026-07-13.
divoom_gui/       pywebview desktop "Control Center" — presentation only. A thin
                  client of the daemon (owns no BLE connection). macOS today.
                  daemon_bridge.py re-exports divoom_client.daemon_client.
```

Both Rust crates are members of one Cargo workspace (root `Cargo.toml`), building
into a single repo-local `target/` pinned by `.cargo/config.toml`.

### Single-owner model

A BLE connection can be held by exactly **one** process, so the **daemon owns the
device** and everything else is an RPC client:

```mermaid
graph LR
    GUI[divoom_gui pywebview] -- NDJSON over Unix/TCP --> Daemon[divoomd Rust]
    Menubar[divoom-menubar Rust] -- NDJSON --> Daemon
    MCP[divoom-control mcp-server] -- device_call --> Daemon
    CLI[divoom-control CLI] --> Lib[divoom_lib]
    Daemon --> Dev[Divoom device  BLE / BT-SPP / LAN]
    Lib --> Dev
```

- The GUI proxies every device call through the daemon's generic `device_call`
  RPC (`DaemonDeviceProxy`); `current_divoom`/`wall_instance` are proxies, not
  real `Divoom` objects. The GUI auto-spawns the daemon if none is running.
- **The MCP server is also a daemon client** (R28): `divoom-control mcp-server`
  builds its tool catalog against a `DaemonDeviceProxy` rather than opening its
  own BLE connection (which would fight the daemon for the single-owner device).
  `--mac` optional; `--host/--port/--token` target a remote daemon.
- **The CLI** (`divoom_lib.cli`) is a daemon client like the GUI and the MCP
  server: it opens no Bluetooth itself. The only code that can own a device
  directly is the retired library under `examples/divoom_legacy/`, which the
  product never imports (`tests/test_no_direct_facade_in_production.py`).
- **Daemon protocol:** newline-delimited JSON (control plane) over a Unix socket
  (local, trusted) and, optionally, TCP (`--host`/`--port`/`--token`, R19).
  Binary device data (images/GIFs) is shipped via base64 `blobs` only when the
  client is remote; locally, file paths are passed (shared filesystem).
- **Socket-server liveness rules** (`divoomd/src/socket_server.rs`,
  `divoomd/src/subscriptions.rs`). Three invariants, each earned by a daemon
  that went deaf for five days and reported itself as "another program":
  - **The accept loop never stops.** `MAX_CONNECTIONS` (64) bounds fds and
    tasks, not reachability: at the cap the daemon still accepts and refuses in
    one reply line, carrying `daemon_version` so a busy daemon stays
    identifiable to `socket_bind`'s prober. A cap that pauses `accept()` makes
    `connect()` succeed onto the kernel backlog and answer nothing, for every
    command, including `get_status`.
  - **Liveness comes from the peer.** Subscriber activity is measured by bytes
    RECEIVED. The old watchdog reset on every event DELIVERED — the daemon's own
    output — and since events are a broadcast, that moved every subscriber's
    deadline together and ranked nobody.
  - **Subscriptions are a bounded, self-cleaning LRU registry**, budgeted at
    half the connection budget so they can never starve requests. Nothing is
    disturbed until a slot is needed; then the least-recently-active one is
    reclaimed, only if quiet past `RENEGOTIATE_AFTER`, and told to reconnect
    with `{"type":"resubscribe"}`. If every slot is demonstrably active the
    newcomer is refused instead — without that floor, newcomers evict each
    other in a loop.
- **Device-bound text** (tickers, sysmon, notifications) is rasterised with the
  crisp 1-bit bitmap font in `divoom_lib/fonts/` (extracted from the Divoom APK,
  R28) — never an anti-aliased TrueType font, which is unreadable at 16/32/64px.

### Platform support

`divoom_lib` + `divoomd` run on **macOS (Apple silicon) and Linux
(x86_64 / aarch64)** (BLE via bleak/BlueZ;
the network server is platform-neutral). There is no native library to build
per-platform any more — the C encoders are Rust in the daemon binary, so the
platform surface is just the daemon binary itself. macOS-only features degrade
cleanly on Linux:
notification monitoring → idle/"unsupported", now-playing/cover-art → no-op, the
menu-bar agent is macOS-only.

**Intel Macs are not supported** (R66) — Apple dropped them, so did we. 32-bit
targets are not supported on any OS.

`scripts/lib/platform_gate.sh` holds the rule: `divoom_platform_verdict` decides
for one OS and architecture, and `divoom_platform_gate` ends the calling script on
a refusal. Every build and install script calls the gate before it does anything,
with the policy it needs (`core` may build on 64-bit Linux, `macos` may not), and
`DIVOOM_BUILD_OS`/`DIVOOM_BUILD_ARCH` stand in for `uname`, so both directions are
tested on one machine (`tests/test_build_platform_gate.py`). Beside it,
`scripts/release.sh` constrains the cask to `arch: :arm64` (without it Homebrew
installs the arm64 DMG on an Intel Mac), `scripts/check_linux_build.sh` pins the
Linux target triple, and CI builds on declared runners. **A new native build
script calls the gate too**: a hard failure per reject branch, never an `arch`
`case` whose `*)` warns and builds anyway (skill `target-platform-policy`).

## Library system overview

The library is a facade supporting multi-transport (BLE, Bluetooth Classic SPP,
and local LAN Wi-Fi HTTP) connection routing.

```mermaid
graph TD
    User[User Script / GUI Bridge] --> Divoom[Divoom Facade (divoom.py)]
    Divoom --> Modules[Sub-modules: light, media, system, tools]
    Divoom --> DivoomConnection[DivoomConnection (connection.py)]
    DivoomConnection --> Bleak[BleakClient (BLE)]
    DivoomConnection --> BTSpp[BTSppTransport (BT Classic SPP/RFCOMM)]
    DivoomConnection --> Lan[LanTransport (LAN HTTP :9000)]
    Bleak --> Device[Physical Divoom Device]
    BTSpp --> Device
    Lan --> Device
```

### Key Components

*   **`examples/divoom_legacy/divoom.py` (`Divoom`)** (retired from the product 2026-09-14, kept standalone under `examples/`): The direct-to-device facade orchestrator. It registers all functional submodules and exposes clean, high-level APIs to user scripts and bridge controllers, delegating connection states and command routing to `DivoomConnection`.
*   **`divoom_lib/connection.py` (`DivoomConnection`)**: The central transport controller that manages connection state lifecycles and routes encoded frames over BLE, Bluetooth Classic RFCOMM (`BTSppTransport`), or Wi-Fi (`LanTransport`).
*   **`divoom_lib/bt_spp_transport.py` (`BTSppTransport`)**: Async Bluetooth Classic SPP RFCOMM driver utilizing macOS `IOBluetooth` delegates and dedicated run loops to bypass DriverKit daemon hangs and talk to classic devices (Timoo, Tivoo, Ditoo, etc.).
*   **`examples/divoom_legacy/lan_transport.py` (`LanTransport`)** (retired): Local Wi-Fi HTTP client that sends stateless POST JSON commands to Divoom screens (e.g. Pixoo 64) over port `:9000`.
*   **`divoom_lib/framing.py`**: A pure functional library containing stateless helpers for encoding/decoding basic and iOS LE protocol packets, checksum calculation, and payload byte escaping.
*   **`examples/divoom_legacy/protocol.py` (`DivoomProtocol`)** (retired): A thin, backward-compatible subclass of `Divoom` kept to prevent breaking old client integrations.
*   **`divoom_lib/models/`**: Configuration models (`DivoomConfig`), constants, and command code schemas.
*   **`examples/divoom_legacy/{display,system,media,scheduling,tools}/`** (retired): Decoupled domain submodules wrapping raw commands — now the executable spec the daemon's `device_call` arms are gated against (`tools/check_positional_args.py`, `examples/tests/test_device_call_parity.py`).

## Communication Protocols

Divoom devices use two distinct protocols over BLE, as well as a local HTTP API over Wi-Fi. The library supports all these transports.

### 1. Basic Protocol (Timebox Evo / SPP-like)
Used by older devices or specific modes.
*   **Structure**: `0x01` (Start) + `Length` (2 bytes, LSB) + `Payload` + `Checksum` (2 bytes, LSB) + `0x02` (End).
*   **Payload Escaping**: Certain bytes in the payload (`0x01`, `0x02`, `0x03`) are escaped using `0x03` + `byte + 0x03`.
*   **Responses**: Often framed with `0x04 <CMD> 0x55 ...`.

### 2. iOS LE Protocol
Used by newer devices (Pixoo, Ditoo) for more reliable BLE communication.
*   **Structure**: `HEADER` (4 bytes) + `Length` (2 bytes) + `Command` (1 byte) + `Packet Num` (4 bytes) + `Payload` + `Checksum` (2 bytes).
*   **Header**: `0xfe 0xef 0xaa 0x55` (defined in `models.IOS_LE_MESSAGE_HEADER`).
*   **No Escaping**: The payload is sent raw within the frame.

### 3. Mixed Protocol & Agnostic Parsing
Many modern Divoom BLE firmwares require commands to be written in the **iOS LE Protocol** format, but emit acknowledgements or response payloads in the **Basic Protocol** format. 
*   To resolve this, the library utilizes **Protocol-Agnostic Response Parsing** inside `DivoomConnection._notification_handler()`. It dynamically inspects incoming message headers to correctly unpack Basic or iOS LE response frames on the fly.

### 4. Local Wi-Fi HTTP Protocol (LAN)
WiFi-capable models (e.g. Pixoo 64) expose a stateless REST server over the local network:
*   **Structure**: JSON POST requests on `http://<ip>:9000/divoom_api`.
*   **Fields**: `{"Command": "<action>", "LocalToken": 0, ...}`
*   **Transport Abstraction**: The library uses `divoom_lib/transport.py` to route calls transparently via BLE, LAN, Cloud (remote Divoom server), or External (3rd-party APIs) based on command configurations.

## Architectural Principles (Linus & Uncle Bob)

The system architecture is governed by strict technical guidelines established during our core codebase review:
1.  **Low-Level Data Efficiency (Linus)**: Enforce pure binary buffers (`bytearray` or `bytes`) for parsing and notification handling. Avoid list-backed queues for bytes and hex-to-byte round-trips. Keep hot-path logs lazy to prevent garbage collection churn.
2.  **Event Loop Safety (Linus)**: Disk and file-system I/O (such as cache reads/writes) must never block the asyncio loop; always run blocking operations in worker threads using `asyncio.to_thread`.
3.  **Dependency Inversion (Uncle Bob)**: Decouple high-level modules (e.g. Light, Clock, Sleep) from concrete BLE clients. All sub-modules must depend on the `CommandSender` Protocol interface, allowing standalone unit testing and connection protocol swapping.
4.  **Domain Exceptions (Uncle Bob)**: All Bluetooth, transport, and validation logic should raise domain-specific subclasses (e.g., `DeviceConnectionError`) instead of generic exception strings.

## "Gotchas" & Clarifications for AI Agents

1.  **Inheritance-based Deduplication**: Previously, `DivoomProtocol` and `Divoom` were parallel classes. They have been collapsed; `DivoomProtocol` now inherits directly from the unified `Divoom` orchestrator, with framing and escape routines moved to `divoom_lib/framing.py`.
2.  **Framing Context**: The `_framing_context` manager in `Divoom` dynamically switches between standard basic framing and iOS LE protocols to support multi-device transparent compatibility.
3.  **Notification Handling**: Responses are asynchronous. The client pushes bytes into a `notification_queue`, and requests wait via `asyncio.wait_for(queue.get(), timeout)`.
4.  **Generic ACKs**: A generic acknowledgment `0x33` is automatically parsed and ignored by `wait_for_response` when the device is preparing real data responses.

---

## Strict Architectural Standards

To maintain high maintainability, rapid semantic searches, and easy codebase updates for both human developers and AI agents, the project targets a strict limit:
*   **No File Above 500 Lines of Code (LOC)**: no Python/C/JS/CSS source file in
    `divoom_lib`/`divoom_client`/`divoom_gui` exceeds 500 LOC.
*   **Status (2026-06): enforced + clean.** The 2026-06 regression (11 oversized
    files incl. `gui_api.py` 921, `daemon.py` 730) was fully retired via R23
    (gui_api/daemon collaborator splits, cli→cli_commands, constants→
    constants_scheduling, media_sync→audio_visualizer, downsample→downsample_kernel
    + web_ui splits). goh's file-length step (`GOH_MAX_LINES` in `.gatesrc`)
    fails the gate on any new >500-LOC file (no source file is exempt).
*   **Agent/Developer Rationale**:
    *   **LLM Context Optimization**: Under 500 LOC ensures an AI assistant can read and reason about the *entire* file without truncation or loss of precision.
    *   **Strict Modularity**: A 500 LOC ceiling forces developers to apply the Single Responsibility Principle, separating framing logic, networking, and data processing.
    *   **Faster Test Runs**: Smaller files encourage discrete unit test files, improving local caching and test execution speed.

---

##  Working with this Codebase: AI Agent Self-Reflections

To make working with the `divoom-control` codebase easier, faster, and more robust, future stages should prioritize the following enhancements:

### 1. Unified Declarative Command Registry
Instead of splitting byte parsing, argument packs, and command codes across `models.py` and display helper files (e.g. VJ effects and Alarm configurations), we should construct a single, **declarative schema registry** (such as JSON or typed Python dataclasses).
*   **Benefits**: Allows AI coding agents to map newly reverse-engineered APK command IDs to byte packing schemas instantly without tracing through duplicate class methods.

### 2. High-Fidelity Loopback BLE Simulation Server
Developing a comprehensive mock client simulation framework (like a loopback socket server or a local Bluetooth mock that responds with authentic Divoom response packets for time, channels, and custom visuals).
*   **Benefits**: Unit tests can run without real hardware, validating entire connection lifecycles, retries, and escaping structures in full loopback speed.

### 3. Modular Decoupling of God Objects
Refactoring the tight bi-directional references between the main `Divoom` entry object and its display sub-modules (e.g., passing a thin, abstract connection proxy delegate to `Light` instead of the whole concrete `Divoom` parent).
*   **Benefits**: Modules can be imported, tested, and upgraded in absolute isolation.

---

## Development Workflow

1.  **Modify Code**: Make changes in `divoom_lib/`.
2.  **Verify**: Run unit tests (`pytest`).
3.  **Mock Test**: Use `scripts/mock_device.py` (if available) to verify protocol logic without hardware.
