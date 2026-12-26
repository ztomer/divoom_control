//! divoomd — native (Rust) port of the Divoom daemon.
//!
//! Built in parallel to the since-archived Python daemon server; the
//! Python implementation stays ground truth and this is switched in only at 100%
//! socket + hardware parity. See docs/ROADMAP.md.
//!
//! Phase 2 (protocol core) lands here first: wire framing, then models, the BLE
//! notify/response correlation, and the command queue — each pinned to the Python
//! behavior by parity tests.

#[cfg(test)]
mod activity_echo_tests;
pub mod ancs;
pub mod arg_bounds;
pub mod art;
pub mod art_codec;
pub mod art_hot;
pub mod art_source;
pub mod autoprobe;
pub mod bind_failure;
#[cfg(feature = "ble")]
pub mod ble;
#[cfg(feature = "ble")]
pub mod ble_fault;
#[cfg(test)]
mod c7_positional_tests;
#[cfg(feature = "ble")]
pub mod central;
#[cfg(test)]
mod channel_select_tests;
pub mod civil_time;
pub mod cli_args;
pub mod cloud;
mod cloud_category;
pub mod cloud_cmds;
mod cloud_dials;
mod cloud_photo;
mod cloud_playlist;
pub mod cloud_store;
pub mod command_args;
#[cfg(test)]
mod command_args_tests;
pub mod command_model;
pub mod command_names;
pub mod command_queue;
pub mod commands;
#[cfg(test)]
mod connection_owner_tests;
pub mod connections;
pub mod daemon;
#[cfg(feature = "ble")]
pub mod daemon_ble;
pub mod daemon_connect;
pub mod daemon_mock;
mod daemon_status;
pub mod daemon_target;
pub mod deadlines;
pub mod device;
pub mod device_call;
pub mod error_code;
pub mod events;
pub mod framing;
pub mod gallery_store;
#[cfg(test)]
mod gallery_store_tests;
pub mod home;
#[cfg(test)]
mod home_isolation_tests;
pub mod hot_progress;
pub mod hot_verdict;
pub mod hotchannel_fetches;
pub mod image_encode;
pub mod image_fit;
pub mod image_proc;
pub mod lan;
pub mod lease;
#[cfg(test)]
mod link_loss_tests;
pub mod links;
pub mod live_jobs;
#[cfg(target_os = "macos")]
pub mod macos_notifications;
pub mod mcp;
mod mcp_catalog;
pub mod mcp_daemon;
mod mcp_more_tools;
mod mcp_preview;
pub mod mcp_tools;
pub mod media;
#[cfg(test)]
mod mock_channel_tests;
#[cfg(test)]
mod mock_device_tests;
#[cfg(test)]
mod mock_device_tests2;
#[cfg(test)]
mod mock_levels_tests;
#[cfg(test)]
mod mock_scroll_tests;
#[cfg(test)]
mod mock_scrolling_text_tests;
#[cfg(test)]
mod mock_tools_tests;
pub mod mock_transport;
pub mod models;
pub mod monthly_best;
pub mod monthly_best_link;
pub mod monthly_best_push;
#[cfg(test)]
mod monthly_best_tests;
#[cfg(target_os = "macos")]
pub mod notification_db;
#[cfg(target_os = "macos")]
pub mod notification_routing;
pub mod now_playing;
pub mod outside;
#[cfg(test)]
mod outside_requests_tests;
#[cfg(test)]
mod outside_tests;
pub mod owner_alert;
pub mod packets;
#[cfg(test)]
mod packets_tests;
pub mod palette_table;
pub mod panel_features;
pub mod panel_id;
pub mod panel_model;
pub mod panel_screens;
pub mod panel_set;
#[cfg(test)]
mod panel_set_tests;
#[cfg(test)]
mod panel_size_tests;
pub mod panels;
pub mod panels_admitted;
pub mod panels_import;
pub mod panels_record;
pub mod panels_store;
pub mod paths;
#[cfg(test)]
mod pixel_art_native_tests;
pub mod plural;
#[cfg(test)]
mod plural_tests;
pub mod preview_url;
pub mod private_file;
pub mod protocol;
pub mod render_widget;
#[cfg(test)]
mod render_widget_tests;
#[cfg(test)]
mod reply_code_sweep_tests;
#[cfg(test)]
mod reply_shape_scan_tests;
pub mod response;
pub mod screen_channel;
#[cfg(test)]
mod screen_channel_tests;
pub mod screen_previews;
pub mod secret_store;
pub mod settings_devices;
#[cfg(test)]
mod settings_read_tests;
pub mod socket_bind;
pub mod socket_owner;
pub mod socket_path;
pub mod socket_server;
pub mod spp;
pub mod spp_bridge_protocol;
pub mod store_file;
pub mod subscriptions;
pub mod sync_artwork;
#[cfg(test)]
pub(crate) mod test_pause;
pub mod transport;
pub mod verbs;
pub mod wall;
#[cfg(test)]
mod wall_lan_tests;
#[cfg(test)]
mod wall_outcome_tests;
#[cfg(test)]
mod wall_preview_tests;
pub mod watchdog;
pub mod weather;
pub mod wire;
