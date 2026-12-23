//! The Device Settings reads answer what the PANEL said, or that it said
//! nothing (DV.DEVICESETTINGSVALUES).
//!
//! The pane showed 12-hour, Celsius and Normal for every panel: the hour type
//! and the temperature unit had no read at all. Both are read with the
//! command that SETS them, carrying 0xFF; any other byte there changes the
//! panel, so the exact bytes are pinned.

use crate::daemon::{Daemon, DeviceTransport};
use crate::mock_transport::MockTransport;
use crate::protocol::make_request;
use crate::socket_server::Handler;
use serde_json::{json, Value};

const PANEL: &str = "SETTINGS_PANEL";

/// (the read, its command, the bytes that ask without setting).
const SWITCH_READS: &[(&str, u8, &[u8])] = &[
    ("get_hour_type", 0x2c, &[0xff]),
    ("system.get_hour_type", 0x2c, &[0xff]),
    ("time.get_hour_type", 0x2c, &[0xff]),
    ("get_temp_type", 0x2b, &[0xff]),
    ("system.get_temp_type", 0x2b, &[0xff]),
    ("device.get_temp_type", 0x2b, &[0xff]),
    ("device.get_low_power", 0xb3, &[]),
];

async fn panel() -> (Daemon, MockTransport) {
    let d = Daemon::new();
    let reply = d
        .handle(make_request(
            "connect",
            Some(json!({ "mock": true, "mac": PANEL, "name": "Ditoo" })),
            None,
        ))
        .await;
    assert_eq!(reply["success"], json!(true), "{reply}");
    let dev = d.fleet.get(PANEL).await.expect("the panel is in the fleet");
    let transport = dev.transport().await.expect("the panel is linked");
    let mock = match &*transport {
        DeviceTransport::Mock(m) => m.clone(),
        _ => panic!("expected the mock transport"),
    };
    mock.sent_commands.lock().unwrap().clear();
    (d, mock)
}

async fn call(d: &Daemon, method: &str) -> Value {
    d.handle(make_request(
        "device_call",
        Some(json!({ "method": method, "args": [], "mac": PANEL })),
        None,
    ))
    .await
}

fn stage(mock: &MockTransport, command: u8, answer: &[u8]) {
    mock.simulated_responses
        .lock()
        .unwrap()
        .insert(command, answer.to_vec());
}

#[tokio::test]
async fn a_setting_read_asks_without_setting_and_answers_the_panels_value() {
    for (method, command, asks) in SWITCH_READS {
        for value in [1u8, 0] {
            let (d, mock) = panel().await;
            stage(&mock, *command, &[value]);
            let reply = call(&d, method).await;
            assert_eq!(reply["success"], json!(true), "{method}: {reply}");
            assert_eq!(reply["result"], json!(value), "{method}: {reply}");
            assert_eq!(
                *mock.sent_commands.lock().unwrap(),
                vec![(*command, asks.to_vec())],
                "{method} must ask, not set"
            );
        }
    }
}

#[tokio::test]
async fn a_silent_panel_is_unread_not_zero() {
    for (method, _, _) in SWITCH_READS {
        let (d, _mock) = panel().await;
        let reply = call(&d, method).await;
        assert_eq!(reply["success"], json!(false), "{method}: {reply}");
        assert_eq!(reply["code"], json!("device_failed"), "{method}: {reply}");
        assert!(reply.get("result").is_none(), "{method}: {reply}");
    }
}

/// A firmware that only echoes the 0xFF it was asked with has named neither
/// value; passing that on would light a pill for it.
#[tokio::test]
async fn an_answer_that_is_neither_value_is_unread() {
    for (method, command, _) in SWITCH_READS {
        let (d, mock) = panel().await;
        stage(&mock, *command, &[0xff]);
        let reply = call(&d, method).await;
        assert_eq!(reply["success"], json!(false), "{method}: {reply}");
        assert_eq!(reply["code"], json!("device_failed"), "{method}: {reply}");
        assert!(
            reply["error"].as_str().is_some_and(|e| e.contains("0xff")),
            "{method} must name the byte: {reply}"
        );
    }
}
