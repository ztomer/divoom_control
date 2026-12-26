//! The panel record's shape, its rules, and how a panel learns its name and
//! model. Nothing here reads or writes a file.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

use crate::panel_id::PanelId;
use crate::panel_model;

/// The shape written here. A slice that adds a field raises it, so an older
/// daemon leaves the file alone instead of dropping what it does not know.
pub const VERSION: u64 = 1;

/// A panel's id: `p-` and a UUID. Made here and nowhere else, and never to be
/// taken for an address, nor an address for it.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(transparent)]
pub struct Id(String);

impl Id {
    fn new() -> Self {
        Self(format!("p-{}", uuid::Uuid::new_v4()))
    }

    fn is_whole(&self) -> bool {
        self.0
            .strip_prefix("p-")
            .is_some_and(|id| uuid::Uuid::parse_str(id).is_ok_and(|u| u.to_string() == id))
    }
}

/// One way to reach a panel.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "lowercase", deny_unknown_fields)]
pub enum Address {
    /// The UUID `CoreBluetooth` on this Mac made up for it.
    Ble { value: String },
    /// Its Bluetooth MAC.
    Mac { value: String },
    /// `BlueZ`'s name for it.
    Bluez { value: String },
    /// Its place on the network.
    Lan { ip: String },
    /// A practice panel's name: any text.
    Mock { value: String },
}

impl Address {
    /// The address `text` spells, or `None` when it spells none.
    #[must_use]
    pub fn parse(text: &str) -> Option<Self> {
        let value = PanelId::parse(text)?.to_string();
        Some(match value.strip_prefix("LAN:") {
            Some(ip) => Self::Lan { ip: ip.to_string() },
            None if value.contains("/dev_") => Self::Bluez { value },
            None if value.contains(':') => Self::Mac { value },
            None => Self::Ble { value },
        })
    }

    pub(crate) fn of_link(text: &str, mock: bool) -> Option<Self> {
        if mock {
            return Some(Self::Mock {
                value: text.to_string(),
            });
        }
        Self::parse(text)
    }

    /// The address as every command and answer spells it.
    fn text(&self) -> String {
        match self {
            Self::Ble { value }
            | Self::Mac { value }
            | Self::Bluez { value }
            | Self::Mock { value } => value.clone(),
            Self::Lan { ip } => format!("LAN:{ip}"),
        }
    }

    /// Whether it is spelled the one way its kind is.
    fn is_whole(&self) -> bool {
        match self {
            Self::Mock { value } => !value.is_empty(),
            other => Self::parse(&other.text()).as_ref() == Some(other),
        }
    }
}

/// `text` as addresses are compared: in one spelling, whatever its case.
pub(crate) fn key(text: &str) -> String {
    PanelId::parse(text)
        .map_or_else(|| text.to_string(), |id| id.to_string())
        .to_ascii_lowercase()
}

/// Who said it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum By {
    /// The panel, by the name it sends out.
    Heard,
    Owner,
}

/// One panel.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Panel {
    pub id: Id,
    /// What it is called; empty until a name is known.
    pub name: String,
    pub name_by: By,
    /// The last name it sent out.
    pub heard_name: Option<String>,
    /// The vendor app's name for its model.
    pub model: Option<String>,
    pub model_by: Option<By>,
    pub addresses: Vec<Address>,
    pub first_seen: Option<String>,
    pub last_seen: Option<String>,
}

impl Panel {
    fn new(address: Address, first_seen: Option<String>) -> Self {
        Self {
            id: Id::new(),
            name: String::new(),
            name_by: By::Heard,
            heard_name: None,
            model: None,
            model_by: None,
            addresses: vec![address],
            first_seen,
            last_seen: None,
        }
    }

    pub(crate) fn is_at(&self, text: &str) -> bool {
        let text = key(text);
        self.addresses.iter().any(|a| key(&a.text()) == text)
    }

    /// Its addresses, as they are compared.
    pub(crate) fn keys(&self) -> impl Iterator<Item = String> + '_ {
        self.addresses.iter().map(|a| key(&a.text()))
    }

    pub(crate) fn is_practice(&self) -> bool {
        self.addresses
            .iter()
            .any(|a| matches!(a, Address::Mock { .. }))
    }

    /// What it is, by its model; without one, by the name `live` its link has
    /// for it, or the last one it sent out.
    pub(crate) fn what(&self, live: Option<&str>) -> panel_model::Panel {
        let by_owner = self.model_by == Some(By::Owner);
        self.model
            .as_deref()
            .and_then(|m| panel_model::of_model(m, if by_owner { "owner" } else { "name" }))
            .unwrap_or_else(|| panel_model::from_name(live.or(self.heard_name.as_deref())))
    }
}

/// Every panel the owner has, as it is in `panels.json`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Record {
    pub version: u64,
    /// Rises with every change.
    pub rev: u64,
    pub panels: Vec<Panel>,
    /// What was taken over from an older file, and when: `links.json:panels`.
    /// By file and facts, because other facts of the same file move later.
    pub imported: BTreeMap<String, String>,
}

impl Default for Record {
    fn default() -> Self {
        Self {
            version: VERSION,
            rev: 0,
            panels: Vec::new(),
            imported: BTreeMap::new(),
        }
    }
}

impl Record {
    /// The rules a record keeps, checked when it is read and before it is
    /// written.
    ///
    /// # Errors
    ///
    /// The rule that is broken. It names no address: it goes to the log.
    pub fn check(&self) -> Result<(), String> {
        let mut ids = Vec::new();
        let mut addresses = Vec::new();
        for panel in &self.panels {
            if !panel.id.is_whole() {
                return Err("a panel's id is not p- and a UUID".to_string());
            }
            if panel.addresses.is_empty() {
                return Err("a panel has no address".to_string());
            }
            if !panel.addresses.iter().all(Address::is_whole) {
                return Err("a panel's address is not one of its kind".to_string());
            }
            if panel.model.is_some() != panel.model_by.is_some() {
                return Err("a model does not say who gave it, or the other way".to_string());
            }
            ids.push(panel.id.0.clone());
            addresses.extend(panel.addresses.iter().map(|a| key(&a.text())));
        }
        if has_twice(ids) {
            return Err("two panels have one id".to_string());
        }
        if has_twice(addresses) {
            return Err("an address belongs to two panels".to_string());
        }
        Ok(())
    }

    /// This record with `edit` made to it.
    ///
    /// # Errors
    ///
    /// When the result breaks a rule.
    pub fn edited(self, edit: impl FnOnce(&mut Self)) -> Result<Self, String> {
        let mut next = self.clone();
        edit(&mut next);
        next.check()?;
        if next != self {
            next.rev = self.rev + 1;
        }
        Ok(next)
    }

    /// Its practice panels, taken out of it.
    pub fn take_practice(&mut self) -> Vec<Panel> {
        self.panels.extract_if(.., |p| p.is_practice()).collect()
    }

    pub(crate) fn at(&self, text: &str) -> Option<&Panel> {
        self.panels.iter().find(|p| p.is_at(text))
    }

    /// The place in the list of the panel at `address`, made when there is
    /// none. `None` for a practice link to the address of a real panel: it
    /// says nothing about that one.
    pub(crate) fn panel_for(
        &mut self,
        address: Address,
        first_seen: Option<String>,
    ) -> Option<usize> {
        let text = address.text();
        let practice = matches!(address, Address::Mock { .. });
        if !practice {
            self.panels.retain(|p| !(p.is_practice() && p.is_at(&text)));
        }
        if let Some(at) = self.panels.iter().position(|p| p.is_at(&text)) {
            return (self.panels[at].is_practice() == practice).then_some(at);
        }
        self.panels.push(Panel::new(address, first_seen));
        Some(self.panels.len() - 1)
    }

    /// The panel at place `at` sends out `name`.
    pub(crate) fn hear(&mut self, at: usize, name: &str) {
        if name.is_empty() {
            return;
        }
        let is_new = self.panels[at].heard_name.as_deref() != Some(name);
        if is_new && self.panels[at].name_by == By::Heard {
            self.panels[at].name = self.free_name(at, name);
        }
        let panel = &mut self.panels[at];
        panel.heard_name = Some(name.to_string());
        if panel.is_practice() && panel.model_by == Some(By::Heard) {
            // A test links one again as another model.
            (panel.model, panel.model_by) = (None, None);
        }
        if panel.model.is_none() {
            panel.model = panel_model::from_name(Some(name)).model.map(str::to_string);
            panel.model_by = panel.model.as_ref().map(|_| By::Heard);
        }
    }

    /// The owner says the panel at place `at` is a `model`; `None` takes that
    /// back, and its name decides again.
    pub(crate) fn say_model(&mut self, at: usize, model: Option<&str>) {
        let panel = &mut self.panels[at];
        if model.is_none() && panel.model_by != Some(By::Owner) {
            return;
        }
        panel.model = model.map(str::to_string);
        panel.model_by = model.map(|_| By::Owner);
        if let (None, Some(name)) = (model, panel.heard_name.clone()) {
            self.hear(at, &name);
        }
    }

    /// `name`, or with the first free number behind it when a panel other than
    /// the one at `at` has it.
    fn free_name(&self, at: usize, name: &str) -> String {
        let is_taken = |name: &str| {
            let mut others = self.panels.iter().enumerate();
            others.any(|(i, p)| i != at && p.name == name)
        };
        if !is_taken(name) {
            return name.to_string();
        }
        (2..=self.panels.len() + 1)
            .map(|n| format!("{name} {n}"))
            .find(|name| !is_taken(name))
            .unwrap_or_default()
    }
}

fn has_twice(mut all: Vec<String>) -> bool {
    all.sort_unstable();
    all.windows(2).any(|two| two[0] == two[1])
}
