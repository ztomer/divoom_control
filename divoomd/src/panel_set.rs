//! What the owner says about a panel (DV.PANELREGISTRY): today its model, for
//! a panel whose name tells none.
//!
//! `panel_models` lists what can be said, `panel_set` says it. One request
//! changes one panel, and a key this daemon does not know is refused by name:
//! a client that sends one believes it was kept.

use serde_json::{json, Value};

use crate::daemon::Daemon;
use crate::panel_model::{choices, of_model};
use crate::protocol::{err_code, ErrorCode};

/// The keys of a `panel_set` request.
const KEYS: [&str; 2] = ["address", "model"];

/// `panel_models`: the models an owner can choose, each with its size.
#[must_use]
pub fn cmd_panel_models() -> Value {
    let models: Vec<Value> = choices()
        .iter()
        .map(|c| json!({"model": c.model, "name": c.name, "width": c.pixels, "height": c.pixels}))
        .collect();
    json!({"success": true, "models": models})
}

/// The model the request names; `None` in it takes the owner's answer back.
fn model_in(args: &Value) -> Result<Option<&'static str>, String> {
    let other = args.as_object().into_iter().flat_map(|all| all.keys());
    if let Some(key) = other.into_iter().find(|k| !KEYS.contains(&k.as_str())) {
        return Err(format!("panel_set does not know '{key}'"));
    }
    match args.get("model") {
        Some(Value::Null) => Ok(None),
        Some(Value::String(name)) => match of_model(name, "owner") {
            Some(known) => Ok(known.model),
            None => Err(format!(
                "panel_set: no model is called '{name}'; panel_models lists them"
            )),
        },
        _ => Err("panel_set requires 'model' to be a name, or null to take it back".to_string()),
    }
}

/// `panel_set {address, model}`: the owner's answer to "Which model is it?".
/// The clients hear of it as `owned_devices`, on which they ask again what
/// each panel is.
pub(crate) async fn cmd_panel_set(daemon: &Daemon, args: &Value) -> Value {
    let model = match model_in(args) {
        Ok(model) => model,
        Err(why) => return err_code(ErrorCode::BadRequest, &why),
    };
    let address = args["address"].as_str().unwrap_or_default();
    if daemon.panels.snapshot().at(address).is_none() {
        // A link makes a panel known, unless the record could not be changed.
        if let Some(why) = daemon.panels.status()["refused"].as_str() {
            let why = format!("panel_set: the panel at '{address}' could not be kept: {why}");
            return err_code(ErrorCode::Internal, &why);
        }
        return err_code(
            ErrorCode::UnknownDevice,
            &format!("panel_set: no panel is known at '{address}'"),
        );
    }
    let said = daemon.panels.change("its model", |r| {
        if let Some(at) = r.panels.iter().position(|p| p.is_at(address)) {
            r.say_model(at, model);
        }
    });
    if let Err(why) = said {
        return err_code(ErrorCode::Internal, &why);
    }
    let event = crate::daemon_connect::owned_devices_payload(daemon).await;
    let _ = daemon.tx.send(event);
    let mut reply = json!({"success": true, "address": address});
    crate::daemon_status::merge(&mut reply, &daemon.panels.facts(address, None).fields());
    reply
}
