//! Device connection status reply. Split out of `daemon.rs` to keep it under the
//! 500-line house limit.

use serde_json::{json, Value};

use crate::daemon::Daemon;
use crate::transport::DeviceTransport;

impl Daemon {
    /// `device_status`: one panel when `mac` names it. Without a mac, the
    /// panel a mac-less request would go to (the selected one while linked,
    /// else the single linked one); otherwise the fleet summary
    /// (`connected` = any linked, `mac` null, `devices` listed) -- a caller
    /// that did not say which panel gets told there are several.
    pub(crate) async fn device_status(&self, mac: Option<&str>) -> Value {
        let linked = self.fleet.linked().await;
        let target = match mac {
            Some(m) => self.fleet.get(m).await,
            None => self.fleet.resolve_target(None).await.ok(),
        };
        let id_val = target.as_ref().map(|d| d.id.clone());
        let transport = match target {
            Some(ref d) => d.transport().await,
            None => None,
        };
        let connected = if mac.is_some() {
            transport.is_some()
        } else {
            !linked.is_empty()
        };

        let (mac_out, lan_ip) = if let Some(ref dev) = transport {
            match &**dev {
                #[cfg(feature = "ble")]
                DeviceTransport::Ble(_) => (id_val.map_or(Value::Null, Value::String), Value::Null),
                DeviceTransport::Spp(_) => (id_val.map_or(Value::Null, Value::String), Value::Null),
                DeviceTransport::Lan(l) => (Value::Null, Value::String(l.device_ip.clone())),
                DeviceTransport::Mock(_) => {
                    (id_val.map_or(Value::Null, Value::String), Value::Null)
                }
            }
        } else {
            (id_val.map_or(Value::Null, Value::String), Value::Null)
        };

        // P3.1: what each panel IS, resolved here once from what it
        // advertises, so no client has to guess size from a name again.
        let mut devices: Vec<Value> = Vec::with_capacity(linked.len());
        for d in &linked {
            devices.push(self.device_entry(d).await);
        }
        let mut reply = json!({
            "success": true,
            "connected": connected,
            "connection_state": if connected { "connected" } else { "disconnected" },
            "mac": mac_out,
            "lan_ip": lan_ip,
            "wall": false,
            "devices": devices,
            "selected": self.fleet.selected_id(),
        });
        if let (Some(device), Some(transport)) = (&target, &transport) {
            let facts = self.facts_of(&device.id, Some(transport));
            merge(&mut reply, &facts.what.fields());
        }
        reply
    }
}

impl Daemon {
    /// One panel as every listing shows it: its id, link state, whether it is
    /// the active one, and what it is (`crate::panels::Facts::fields`).
    /// `device_status` and `get_topology` both build entries here, so a panel
    /// cannot be described two ways.
    pub(crate) async fn device_entry(&self, d: &crate::device::Device) -> Value {
        let mut e = json!({
            "mac": d.id,
            "connected": d.is_connected().await,
            "selected": self.fleet.is_selected(&d.id),
        });
        let transport = d.transport().await;
        merge(&mut e, &self.facts_of(&d.id, transport.as_deref()).fields());
        // Whether it can be a wall slot, and why not (P6.1).
        let lan = matches!(transport.as_deref(), Some(DeviceTransport::Lan(_)));
        e["wall_refusal"] = if lan {
            json!(crate::wall::LAN_SLOT_REFUSAL)
        } else {
            Value::Null
        };
        e
    }

    /// The panel `id`, linked by `transport` or not. A LAN panel sends out no
    /// name, so without a record of its model it is `unknown`, not guessed.
    pub(crate) fn facts_of(
        &self,
        id: &str,
        transport: Option<&DeviceTransport>,
    ) -> crate::panels::Facts {
        let live = transport.and_then(DeviceTransport::device_name);
        self.panels.facts(id, live.as_deref())
    }

    /// The square edge in pixels of the panel `id`, linked or not; `None` when
    /// nobody knows its model. Pixel art is matched against THIS, never
    /// against a size a caller passed (D14).
    pub async fn panel_size(&self, id: &str) -> Option<u32> {
        let transport = match self.fleet.get(id).await {
            Some(panel) => panel.transport().await,
            None => None,
        };
        self.facts_of(id, transport.as_deref()).what.pixels
    }
}

pub fn merge(into: &mut Value, fields: &Value) {
    if let (Some(dst), Some(src)) = (into.as_object_mut(), fields.as_object()) {
        for (k, v) in src {
            dst.insert(k.clone(), v.clone());
        }
    }
}
