//! The devices the app's OWN settings register, and the gallery each one wants.
//!
//! # One home for the fact
//!
//! The hot-channel loop used to carry its own list of devices
//! (`hotchannel.json` → `targets`) and its own per-device gallery
//! (`device_galleries`). That list was EMPTY: the loop was enabled, it was
//! scheduled, and it fetched nothing and pushed nothing, for 36 days, with
//! nothing in the log to say so. Meanwhile the app's settings already knew
//! the devices — `config.ini` names each one and the gallery classify it wants.
//!
//! So the fact lives in ONE place: the settings table. The loop reads it, the
//! GUI writes it, and there is no second list to fill and no second list to
//! drift. `hotchannel.json` keeps what is genuinely the LOOP's own — whether
//! it runs, and how often.
//!
//! # Two facts, two tables
//!
//! A panel may like a gallery style and take no monthly push, so the style and
//! the push are two choices:
//!
//! ```ini
//! [gallery]
//! f90d2cc9-420e-65f9-9e06-f9554470fced = 18
//! lan-192.168.1.50 = 3
//! gallery_sort = 1
//!
//! [hot_channel]
//! panels = f90d2cc9-420e-65f9-9e06-f9554470fced, LAN:192.168.1.50
//! ```
//!
//! A file with no `panels` is from an older app, where a `[gallery]` row meant
//! both: its rows ARE its panels, `RESERVED_KEYS` apart. [`PanelId`] decides
//! what names a panel. Anything else is a FINDING: the settings name something
//! the loop cannot resolve, and the loop says so rather than skipping it in
//! silence — a device whose name is wrong must be a failure, not a no-op.

use crate::panel_id::PanelId;
use std::path::PathBuf;

/// The gallery the loop falls back to when the settings name none for a
/// device: the cloud's own default ("Recommend", classify 18).
pub const DEFAULT_CLASSIFY: i64 = crate::cloud::DEFAULT_GALLERY_CLASSIFY;

/// The `[gallery]` table's own keys — settings, NOT devices.
///
/// `default` is the style for a panel with no row of its own, `matrixwall` the
/// virtual wall's; the other two are the gallery view's sort order and
/// file-size filter. They live in the same table because they are the same
/// subject (how the gallery is browsed), and they are listed here so the loop
/// does not try to CONNECT to them.
pub const RESERVED_KEYS: &[&str] = &["default", "matrixwall", "gallery_sort", "gallery_file_size"];

/// Where the app keeps the list of panels the loop pushes to.
pub const PANELS_SECTION: &str = "hot_channel";
/// The key of that list, in [`PANELS_SECTION`].
pub const PANELS_OPTION: &str = "panels";

/// A device the app's settings register, with the gallery it wants.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RegisteredDevice {
    /// The device address the daemon connects to.
    pub address: String,
    /// The cloud gallery classify this device wants (18 = the cloud's own
    /// "Recommend" gallery, which is what the owner calls "monthly best").
    pub classify: i64,
}

/// What the settings table said.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct GallerySettings {
    /// The devices the settings register, in the order they are listed.
    pub devices: Vec<RegisteredDevice>,
    /// Entries that are neither a device nor a known setting: the key and the
    /// raw value. These are findings, not noise — the loop fails on them.
    pub broken: Vec<(String, String)>,
}

impl GallerySettings {
    /// The devices, and nothing else.
    #[must_use]
    pub fn addresses(&self) -> Vec<String> {
        self.devices.iter().map(|d| d.address.clone()).collect()
    }
}

/// `config.ini`, where the app's settings live.
#[must_use]
pub fn config_ini_path() -> Option<PathBuf> {
    Some(crate::cloud::config_dir()?.join("config.ini"))
}

/// The devices the app's settings register, read from `config.ini`.
///
/// A missing or unreadable file is an EMPTY table, not an error: the caller
/// (the loop) turns "no devices" into a loud failure, which is the truth the
/// owner needs — a settings file that cannot be read must not look like a
/// settings file that registers nothing.
#[must_use]
pub fn registered_devices() -> GallerySettings {
    let Some(path) = config_ini_path() else {
        return GallerySettings::default();
    };
    let Ok(text) = std::fs::read_to_string(&path) else {
        return GallerySettings::default();
    };
    parse_settings(&text)
}

/// Read the panels and their styles out of an INI document.
///
/// Pure: the file is read by the caller, so this can be pinned by tests
/// without a home directory.
#[must_use]
pub fn parse_settings(text: &str) -> GallerySettings {
    let mut rows: Vec<(&str, &str)> = Vec::new();
    let mut listed: Option<&str> = None;
    let mut section = "";

    for raw_line in text.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') || line.starts_with(';') {
            continue;
        }
        if let Some(name) = section_name(line) {
            section = name;
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let (key, value) = (key.trim(), value.trim());
        if key.is_empty() {
            continue;
        }
        if section.eq_ignore_ascii_case("gallery") {
            rows.push((key, value));
        } else if section == PANELS_SECTION && key.eq_ignore_ascii_case(PANELS_OPTION) {
            listed = Some(value);
        }
    }

    let fallback = rows
        .iter()
        .find(|(key, _)| key.eq_ignore_ascii_case("default"))
        .and_then(|(_, value)| as_classify(value))
        .unwrap_or(DEFAULT_CLASSIFY);

    let mut panels: Vec<PanelId> = Vec::new();
    let mut broken = Vec::new();
    let mut register = |panel: Option<PanelId>, key: &str, value: &str| match panel {
        Some(panel) if panels.contains(&panel) => {}
        Some(panel) => panels.push(panel),
        None => broken.push((key.to_string(), value.to_string())),
    };
    if let Some(listed) = listed {
        for name in listed.split(',').map(str::trim).filter(|n| !n.is_empty()) {
            register(PanelId::parse(name), PANELS_OPTION, name);
        }
    } else {
        for (key, value) in &rows {
            if !RESERVED_KEYS.iter().any(|r| r.eq_ignore_ascii_case(key)) {
                register(PanelId::from_key(key), key, value);
            }
        }
    }

    let devices = panels
        .into_iter()
        .map(|panel| RegisteredDevice {
            classify: rows
                .iter()
                .find(|(key, _)| PanelId::from_key(key).as_ref() == Some(&panel))
                .and_then(|(_, value)| as_classify(value))
                .unwrap_or(fallback),
            address: panel.to_string(),
        })
        .collect();

    GallerySettings { devices, broken }
}

/// A gallery id (0 is one: the style New), or `None` when the value is not
/// one. The same rule as `divoom_lib/settings_devices.py`'s `_as_classify`.
fn as_classify(value: &str) -> Option<i64> {
    value.parse().ok().filter(|classify| *classify >= 0)
}

/// The section a header line names, if the line is a header.
fn section_name(line: &str) -> Option<&str> {
    let inner = line.strip_prefix('[')?.strip_suffix(']')?;
    Some(inner.trim())
}

#[cfg(test)]
mod tests {
    use super::*;

    const SETTINGS: &str = "\
[gui]
timeout = 120

[gallery]
f90d2cc9-420e-65f9-9e06-f9554470fced = 18
e9a41e1e-9a96-974f-ce44-54f16d616f28 = 18
2b471aee-a9bd-24ab-7d5f-4afd88c16eeb = 18
a9fccb71-3d3d-4de3-c381-0de382cdc4aa = 17
gallery_sort = 1
gallery_file_size = 1
";

    #[test]
    fn the_settings_table_names_the_devices_and_their_gallery() {
        let settings = parse_settings(SETTINGS);
        assert_eq!(
            settings.addresses(),
            vec![
                "f90d2cc9-420e-65f9-9e06-f9554470fced",
                "e9a41e1e-9a96-974f-ce44-54f16d616f28",
                "2b471aee-a9bd-24ab-7d5f-4afd88c16eeb",
                "a9fccb71-3d3d-4de3-c381-0de382cdc4aa",
            ]
        );
        assert_eq!(settings.devices[3].classify, 17);
        assert_eq!(settings.devices[0].classify, 18);
        assert_eq!(settings.broken.len(), 0);
    }

    #[test]
    fn the_tables_own_settings_are_not_devices() {
        let settings = parse_settings(SETTINGS);
        // gallery_sort and gallery_file_size would be pushed to as devices if
        // the reserved set were not honoured.
        assert!(!settings.addresses().iter().any(|a| a.contains("gallery_")));
    }

    #[test]
    fn a_key_the_loop_cannot_resolve_is_a_finding_not_a_skip() {
        let settings = parse_settings("[gallery]\nTimoo-light-4 = 18\n");
        assert_eq!(settings.devices.len(), 0);
        assert_eq!(
            settings.broken,
            vec![("Timoo-light-4".to_string(), "18".to_string())]
        );
    }

    #[test]
    fn a_device_without_a_usable_gallery_falls_back_to_the_default() {
        let settings = parse_settings(
            "[gallery]\ndefault = 17\na9fccb71-3d3d-4de3-c381-0de382cdc4aa = oops\n",
        );
        assert_eq!(settings.devices.len(), 1);
        assert_eq!(settings.devices[0].classify, 17);
    }

    /// New is gallery 0: a choice, not a missing value. The same values the
    /// Python side pins (`tests/test_settings_devices.py`).
    #[test]
    fn the_gallery_new_is_kept_and_an_unusable_value_falls_back() {
        const DEVICE: &str = "a9fccb71-3d3d-4de3-c381-0de382cdc4aa";
        for (default, own, wanted) in [
            ("17", "0", 0),
            ("0", "oops", 0),
            ("17", "", 17),
            ("17", "-1", 17),
            ("", "", DEFAULT_CLASSIFY),
            ("-1", "-1", DEFAULT_CLASSIFY),
            ("oops", "oops", DEFAULT_CLASSIFY),
        ] {
            let table = format!("[gallery]\ndefault = {default}\n{DEVICE} = {own}\n");
            let classify = parse_settings(&table).devices[0].classify;
            assert_eq!(classify, wanted, "default {default:?}, own {own:?}");
        }
    }

    #[test]
    fn the_table_outside_the_gallery_section_is_not_read() {
        let settings =
            parse_settings("[gui]\nlast_connected_device = a9fccb71-3d3d-4de3-c381-0de382cdc4aa\n");
        assert_eq!(settings.devices.len(), 0);
    }

    /// The file the app writes, byte for byte: the app's side asserts it
    /// (`tests/test_hot_channel_panel_list.py`). The last row is a panel that
    /// likes a style and was taken off the push.
    #[test]
    fn the_list_the_app_writes_is_the_list_the_loop_pushes_to() {
        let settings = parse_settings(include_str!("../../tests/fixtures/hot_channel_config.ini"));
        let read: Vec<(&str, i64)> = settings
            .devices
            .iter()
            .map(|d| (d.address.as_str(), d.classify))
            .collect();
        assert_eq!(
            read,
            vec![
                ("f90d2cc9-420e-65f9-9e06-f9554470fced", 18),
                ("LAN:192.168.1.50", 18),
                ("AA:00:00:00:00:01", 9),
            ]
        );
        assert_eq!(settings.broken, vec![]);
    }

    #[test]
    fn an_empty_list_registers_nothing_whatever_styles_are_liked() {
        let settings = parse_settings(
            "[gallery]\na9fccb71-3d3d-4de3-c381-0de382cdc4aa = 3\n\n[hot_channel]\npanels = \n",
        );
        assert_eq!(settings, GallerySettings::default());
    }

    #[test]
    fn a_listed_name_that_is_no_panel_is_a_finding_and_a_repeat_is_not() {
        let settings =
            parse_settings("[hot_channel]\npanels = LAN:10.0.0.2, desk, , lan:10.0.0.2\n");
        assert_eq!(settings.addresses(), vec!["LAN:10.0.0.2"]);
        assert_eq!(
            settings.broken,
            vec![("panels".to_string(), "desk".to_string())]
        );
    }

    #[test]
    fn the_walls_style_is_not_a_panel_the_loop_failed_to_reach() {
        let settings = parse_settings("[gallery]\nmatrixwall = 3\n");
        assert_eq!(settings, GallerySettings::default());
    }
}
