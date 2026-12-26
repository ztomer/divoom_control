//! Build script: on macOS, embed `daemon_info.plist` into the binary as a
//! `__TEXT,__info_plist` section. A loose helper binary needs its own embedded
//! Info.plist (with `NSBluetoothAlwaysUsageDescription`) for macOS TCC to
//! attribute/prompt a Bluetooth grant when the GUI .app spawns it — otherwise
//! `CoreBluetooth` is silently denied (no prompt). No-op on Linux/Windows.

fn main() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        // Linked from the build's own folder, never from this checkout: checkouts
        // share the build folder, and the one that ran this may be gone when
        // another links (a push builds in a copy; tests/embedded_plist.rs).
        let out = std::env::var("OUT_DIR").unwrap();
        let plist = format!("{out}/daemon_info.plist");
        std::fs::copy("daemon_info.plist", &plist).unwrap();
        println!("cargo:rustc-link-arg=-Wl,-sectcreate,__TEXT,__info_plist,{plist}");
        println!("cargo:rerun-if-changed=daemon_info.plist");
    }
}
