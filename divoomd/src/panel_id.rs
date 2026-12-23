//! Which text names a panel, and the one spelling of its name.
//!
//! A panel is named by the address of the link that reaches it: the id
//! `CoreBluetooth` gives it (a UUID), a Bluetooth MAC, `BlueZ`'s name for one
//! (`hci0/dev_<MAC>`), or `LAN:` and an IPv4 address. [`PanelId::parse`] is
//! the only place that decides whether a text is one of those.
//!
//! `divoom_lib/panel_id.py` is the same rule for the app; both run
//! `tests/fixtures/panel_ids.json`.

use std::fmt;
use std::net::Ipv4Addr;

/// A panel's id in its one spelling, so equal ids are the same panel.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PanelId(String);

impl PanelId {
    /// The panel `text` names, or `None` when it names none.
    #[must_use]
    pub fn parse(text: &str) -> Option<Self> {
        let low = text.trim().to_ascii_lowercase();
        if let Some(ip) = low.strip_prefix("lan:") {
            let ip: Ipv4Addr = ip.parse().ok()?;
            return Some(Self(format!("LAN:{ip}")));
        }
        if is_hex_groups(&low, '-', &[8, 4, 4, 4, 12]) {
            return Some(Self(low));
        }
        if is_mac(&low, ':') || is_mac(&low, '-') {
            return Some(Self(low.replace('-', ":").to_ascii_uppercase()));
        }
        let (adapter, mac) = low.split_once("/dev_")?;
        let number = adapter.strip_prefix("hci")?;
        let is_adapter = !number.is_empty() && number.bytes().all(|b| b.is_ascii_digit());
        (is_adapter && is_mac(mac, '_'))
            .then(|| Self(format!("{adapter}/dev_{}", mac.to_ascii_uppercase())))
    }

    /// The panel an INI key names. A key can hold no `:`, so the app writes
    /// `LAN:<ip>` as `lan-<ip>` and a MAC with dashes.
    #[must_use]
    pub fn from_key(key: &str) -> Option<Self> {
        key.strip_prefix("lan-")
            .map_or_else(|| Self::parse(key), |ip| Self::parse(&format!("LAN:{ip}")))
    }
}

impl fmt::Display for PanelId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

fn is_mac(text: &str, separator: char) -> bool {
    is_hex_groups(text, separator, &[2; 6])
}

/// Whether `text` is groups of hex digits of exactly these `lengths`.
fn is_hex_groups(text: &str, separator: char, lengths: &[usize]) -> bool {
    text.split(separator)
        .map(str::len)
        .eq(lengths.iter().copied())
        && text
            .chars()
            .all(|c| c == separator || c.is_ascii_hexdigit())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    /// The cases the app's side runs too (`tests/test_panel_id.py`).
    #[test]
    fn the_shared_cases() {
        let shared: Value =
            serde_json::from_str(include_str!("../../tests/fixtures/panel_ids.json")).unwrap();
        let cases = shared["cases"].as_array().unwrap();
        assert!(cases.len() > 20, "the shared cases are read");
        for case in cases {
            let text = case[0].as_str().unwrap();
            let panel = PanelId::parse(text);
            assert_eq!(
                panel.as_ref().map(ToString::to_string).as_deref(),
                case[1].as_str(),
                "{text:?}"
            );
            if let Some(key) = case[2].as_str() {
                assert_eq!(PanelId::from_key(key), panel, "key {key:?}");
            }
        }
        assert_eq!(PanelId::from_key("lan-not-an-ip"), None);
    }
}
