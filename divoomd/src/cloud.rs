//! Divoom cloud API authentication and token caching.
//! Ported from `divoom_lib/divoom_auth.py`.

// `KeyInit` is load-bearing, not decorative: digest 0.11 removed
// `Mac::new_from_slice`, so `HmacMd5::new_from_slice` no longer resolves
// through `Mac` alone. Deliberately NOT worked around by switching to
// `HmacMd5::new(&key.into())`, which panics inside on a wrong key length
// instead of returning InvalidLength.
use hmac::{Hmac, KeyInit, Mac};
use md5::{Digest, Md5};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

type HmacMd5 = Hmac<Md5>;

const HMAC_KEY: &[u8] = b"DivoomBluetoothDevice<>?";
pub(crate) const TIMEOUT_SECS: u64 = 15;
const AUTH_FAIL_COOLDOWN_SECS: u64 = 120;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DivoomCredentials {
    pub token: i64,
    pub user_id: i64,
    pub email: String,
    pub utc: i64,
}

impl DivoomCredentials {
    #[must_use]
    pub const fn is_valid(&self) -> bool {
        self.token != 0 && self.user_id != 0
    }
}

use std::sync::OnceLock;
static LAST_AUTH_FAIL_AT: OnceLock<Mutex<Option<SystemTime>>> = OnceLock::new();

fn last_auth_fail_at() -> &'static Mutex<Option<SystemTime>> {
    LAST_AUTH_FAIL_AT.get_or_init(|| Mutex::new(None))
}

pub(crate) fn config_dir() -> Option<PathBuf> {
    Some(crate::home::home()?.join(".config").join("divoom-control"))
}

use crate::cloud_store::{load_cache, load_config, save_cache};
use crate::outside::{url, Server};

// Cloud gallery / category / weather endpoints live in `cloud_category.rs` to
// keep this file under the 500-line house limit.
pub use crate::cloud_category::{
    fetch_aid_sleep_list, fetch_gallery, fetch_my_aid_sleep_list, get_category_file_list,
    search_weather_city, DEFAULT_GALLERY_CLASSIFY,
};
pub use crate::cloud_photo::get_photo_albums;

fn md5_hex(s: &str) -> String {
    let mut hasher = Md5::new();
    hasher.update(s.as_bytes());
    let result = hasher.finalize();
    crate::wire::hex(&result)
}

fn hmac_md5_hex(message: &str) -> String {
    let mut mac = HmacMd5::new_from_slice(HMAC_KEY).expect("HMAC can take key of any size");
    mac.update(message.as_bytes());
    let result = mac.finalize();
    crate::wire::hex(&result.into_bytes())
}

pub(crate) use crate::cloud_dials::{get_dial_list, get_dial_types, list_clock_faces};
pub(crate) use crate::cloud_playlist::{get_my_playlists, get_playlist_images};

pub(crate) async fn post_cloud(path: &str, body: &Value) -> Result<Value, String> {
    let client = reqwest::Client::new();
    let url = url(Server::Cloud, path);
    let res = client
        .post(&url)
        .header("Content-Type", "application/json; charset=utf-8")
        .header("Connection", "close")
        .header("User-Agent", "okhttp/4.12.0")
        .json(body)
        .timeout(Duration::from_secs(TIMEOUT_SECS))
        .send()
        .await
        .map_err(|e| e.to_string())?;

    let text = res.text().await.map_err(|e| e.to_string())?;
    let val: Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    Ok(val)
}

async fn login_email(email: &str, pwhash: &str) -> Result<DivoomCredentials, String> {
    let body = json!({
        "Email": email,
        "Password": pwhash,
        "TimeZone": "+0",
        "CountryISOCode": "US",
        "Language": "en",
        "Token": 0,
        "UserId": 0,
        "DeviceId": 0,
    });
    let data = post_cloud("UserLogin", &body).await?;
    let rc = data
        .get("ReturnCode")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(-1);
    if rc == 4 {
        return Err(format!("Email not registered: {email}"));
    }
    if rc == 5 {
        return Err("Password is incorrect".to_string());
    }
    if rc != 0 {
        return Err(format!(
            "UserLogin failed: RC={rc} msg={:?}",
            data.get("ReturnMessage")
        ));
    }
    let token = data
        .get("Token")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(0);
    let user_id = data
        .get("UserId")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(0);
    Ok(DivoomCredentials {
        token,
        user_id,
        email: email.to_string(),
        utc: 0,
    })
}

async fn get_server_utc() -> i64 {
    let body = json!({"Command": "APP/GetServerUTC"});
    if let Ok(data) = post_cloud("APP/GetServerUTC", &body).await {
        if let Some(utc) = data.get("UTC").and_then(serde_json::Value::as_i64) {
            return utc;
        }
    }
    // Unix seconds fit in an i64 until the year 292 million; saturate past that.
    i64::try_from(
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs(),
    )
    .unwrap_or(i64::MAX)
}

async fn login_guest() -> Result<DivoomCredentials, String> {
    let utc = get_server_utc().await;
    let utc_str = utc.to_string();
    let utc_encrypt = hmac_md5_hex(&utc_str);
    // R61 fix: the server (post auth-flow change) requires the bound device's
    // identity on User/NewGuest — a request without Type/SubType/DeviceId/
    // devicePassword is rejected with RC=10. From decompiled
    // BlueDeviceNewDeviceRequest + BaseRequestJson.
    let (device_id, device_pw, dev_type, dev_subtype) = load_virtual_device();
    let body = json!({
        "Command": "User/NewGuest",
        "UTC": utc_str,
        "UTCEncrypt": utc_encrypt,
        "Type": dev_type,
        "SubType": dev_subtype,
        "DeviceId": device_id,
        "devicePassword": device_pw,
        "Token": 0,
        "UserId": 0,
    });
    let data = post_cloud("User/NewGuest", &body).await?;
    let rc = data
        .get("ReturnCode")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(-1);
    if rc != 0 {
        return Err(format!(
            "UserNewGuest failed: RC={rc} msg={:?}",
            data.get("ReturnMessage")
        ));
    }
    let token = data
        .get("Token")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(0);
    let user_id = data
        .get("UserId")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(0);
    Ok(DivoomCredentials {
        token,
        user_id,
        email: String::new(),
        utc,
    })
}

#[must_use]
pub fn get_cached_credentials() -> Option<DivoomCredentials> {
    load_cache()
}

/// # Errors
///
/// When the stored credentials are missing or rejected, and when a recent
/// authentication failure is still inside its back-off window -- the message
/// names the remaining wait, because retrying sooner just burns another
/// rejection.
///
/// # Panics
///
/// If a mutex guarding the shared state is poisoned -- another thread
/// panicked while holding it.
pub async fn get_credentials(force_refresh: bool) -> Result<DivoomCredentials, String> {
    if !force_refresh {
        if let Some(cached) = load_cache() {
            return Ok(cached);
        }
    }

    let (email, password) = load_config();
    let cooldown_expired = {
        let guard = last_auth_fail_at().lock().unwrap();
        guard.is_none_or(|t| {
            t.elapsed().unwrap_or_default() > Duration::from_secs(AUTH_FAIL_COOLDOWN_SECS)
        })
    };

    if !email.is_empty() && !password.is_empty() && (force_refresh || cooldown_expired) {
        let pwhash = md5_hex(&password);
        match login_email(&email, &pwhash).await {
            Ok(creds) => {
                let _ = save_cache(&creds);
                return Ok(creds);
            }
            Err(e) => {
                // fall back to guest
                eprintln!("[Wrn] Email login failed: {e} — falling back to guest");
            }
        }
    }

    if !cooldown_expired {
        let remaining = {
            let guard = last_auth_fail_at().lock().unwrap();
            let elapsed = guard.unwrap().elapsed().unwrap_or_default().as_secs();
            drop(guard);
            AUTH_FAIL_COOLDOWN_SECS.saturating_sub(elapsed)
        };
        return Err(format!(
            "Divoom cloud auth unavailable (retry in {remaining}s)"
        ));
    }

    match login_guest().await {
        Ok(creds) => {
            let _ = save_cache(&creds);
            Ok(creds)
        }
        Err(e) => {
            *last_auth_fail_at().lock().unwrap() = Some(SystemTime::now());
            Err(e)
        }
    }
}

/// Register a new virtual Bluetooth device identity with the cloud
/// (`BlueDevice/NewDevice`) and persist it to `virtual_device.json`, or
/// return the existing one if already registered. This is the 2026-07-14
/// fix for AidSleep/GetAllList's RC=3 mystery (see `cloud_category.rs`'s
/// `get_aid_sleep_list` — full writeup in `divoom_lib/cloud.py`, Python
/// counterpart of this function is `divoom_auth.ensure_virtual_device`):
/// device-scoped cloud calls need a `BluetoothDeviceId` the server actually
/// issued, not a client-side placeholder. One-time cost per machine/account.
pub(crate) async fn ensure_virtual_device() -> Result<(i64, i64), String> {
    let (device_id, device_pw, _, _) = load_virtual_device();
    if device_id != 0 {
        return Ok((device_id, device_pw));
    }
    let creds = get_credentials(false).await?;
    let utc = get_server_utc().await;
    let utc_str = utc.to_string();
    let utc_encrypt = hmac_md5_hex(&utc_str);
    let (type_, subtype) = (1i64, 1i64);
    let body = json!({
        "Command": "BlueDevice/NewDevice",
        "Token": creds.token,
        "UserId": creds.user_id,
        "DeviceId": 0,
        "UTC": utc_str,
        "UTCEncrypt": utc_encrypt,
        "Type": type_,
        "SubType": subtype,
    });
    let data = post_cloud("BlueDevice/NewDevice", &body).await?;
    let rc = data
        .get("ReturnCode")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(-1);
    if rc != 0 {
        return Err(format!(
            "BlueDevice/NewDevice failed: RC={rc} msg={:?}",
            data.get("ReturnMessage")
        ));
    }
    let new_device_id = data
        .get("BluetoothDeviceId")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(0);
    let new_device_pw = data
        .get("DevicePassword")
        .and_then(serde_json::Value::as_i64)
        .unwrap_or(0);
    let _ = crate::cloud_store::save_virtual_device(new_device_id, new_device_pw, type_, subtype);
    Ok((new_device_id, new_device_pw))
}

pub(crate) fn load_virtual_device() -> (i64, i64, i64, i64) {
    let mut device_id = 0i64;
    let mut device_pw = 0i64;
    let mut dev_type = 0i64;
    let mut dev_subtype = 0i64;
    if let Some(mut path) = config_dir() {
        path.push("virtual_device.json");
        if path.exists() {
            if let Ok(content) = std::fs::read_to_string(&path) {
                if let Ok(val) = serde_json::from_str::<Value>(&content) {
                    device_id = val
                        .get("BluetoothDeviceId")
                        .and_then(serde_json::Value::as_i64)
                        .unwrap_or(0);
                    device_pw = val
                        .get("DevicePassword")
                        .and_then(serde_json::Value::as_i64)
                        .unwrap_or(0);
                    dev_type = val
                        .get("Type")
                        .and_then(serde_json::Value::as_i64)
                        .unwrap_or(0);
                    dev_subtype = val
                        .get("SubType")
                        .and_then(serde_json::Value::as_i64)
                        .unwrap_or(0);
                }
            }
        }
    }
    (device_id, device_pw, dev_type, dev_subtype)
}

/// Serializes tests that touch shared mutable global state (env vars, HOME,
/// Divoom cloud auth) across modules. Compiled only under `#[cfg(test)]`, so it
/// is never dead in production builds and other test modules reach it via
/// `crate::cloud::TEST_MUTEX`. A `tokio` mutex because the tests hold the guard
/// across `.await` points (a `std` guard would block the executor).
#[cfg(test)]
pub(crate) static TEST_MUTEX: OnceLock<tokio::sync::Mutex<()>> = OnceLock::new();

#[cfg(test)]
mod tests {
    use super::*;
    use crate::outside_tests::FakeServer;
    use std::fs;
    use tempfile::TempDir;

    fn lock_test() -> tokio::sync::MutexGuard<'static, ()> {
        TEST_MUTEX
            .get_or_init(|| tokio::sync::Mutex::new(()))
            .blocking_lock()
    }

    #[test]
    fn test_md5_hex_hash() {
        let hash = md5_hex("hello_world");
        assert_eq!(hash, "99b1ff8f11781541f7f89f9bd41c4a17");
    }

    #[test]
    fn test_hmac_md5_hex() {
        let hash = hmac_md5_hex("1719561234");
        assert_eq!(hash, "480343a678a9a150b8ca44580404392c");
    }

    #[test]
    fn test_load_config() {
        let _lock = lock_test();
        let temp = TempDir::new().unwrap();
        std::env::set_var("HOME", temp.path());

        let conf_dir = temp.path().join(".config").join("divoom-control");
        fs::create_dir_all(&conf_dir).unwrap();

        let config_ini = "[divoom]\nemail = test_user@divoom.com\npassword = test_password_123\n";
        fs::write(conf_dir.join("config.ini"), config_ini).unwrap();

        // Through the seam with NO backend: the real `load_config` would
        // migrate this password into the host's keychain.
        let (email, password) =
            crate::cloud_store::load_config_with(&conf_dir.join("config.ini"), None);
        assert_eq!(email, "test_user@divoom.com");
        assert_eq!(password, "test_password_123");
    }

    #[test]
    fn test_cache_lifecycle() {
        let _lock = lock_test();
        let temp = TempDir::new().unwrap();
        std::env::set_var("HOME", temp.path());

        assert!(get_cached_credentials().is_none());

        let creds = DivoomCredentials {
            token: 98765,
            user_id: 4321,
            email: "test_cache@divoom.com".to_string(),
            utc: 1_234_567,
        };

        assert!(save_cache(&creds).is_ok());

        let cached = get_cached_credentials().unwrap();
        assert_eq!(cached.token, 98765);
        assert_eq!(cached.user_id, 4321);
        assert_eq!(cached.email, "test_cache@divoom.com");
        assert_eq!(cached.utc, 1_234_567);

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let cache_file = temp
                .path()
                .join(".config")
                .join("divoom-control")
                .join("auth_token.json");
            let metadata = fs::metadata(cache_file).unwrap();
            let mode = metadata.permissions().mode();
            assert_eq!(mode & 0o777, 0o600);
        }

        let cache_file = temp
            .path()
            .join(".config")
            .join("divoom-control")
            .join("auth_token.json");
        let content = fs::read_to_string(&cache_file).unwrap();
        let mut val: serde_json::Value = serde_json::from_str(&content).unwrap();

        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        val["saved_at"] = serde_json::Value::Number((now - 24 * 3600).into());
        fs::write(&cache_file, serde_json::to_string(&val).unwrap()).unwrap();

        assert!(get_cached_credentials().is_none());
    }

    #[tokio::test]
    async fn test_auth_failure_cooldown() {
        let _lock = TEST_MUTEX
            .get_or_init(|| tokio::sync::Mutex::new(()))
            .lock()
            .await;
        let temp = TempDir::new().unwrap();
        std::env::set_var("HOME", temp.path());
        // Keep the host's keychain out of a unit test.
        std::env::set_var(crate::secret_store::ENV_OVERRIDE, "file");

        let cloud = FakeServer::start(Server::Cloud, |path| match path {
            "APP/GetServerUTC" => json!({"UTC": 1_700_000_000}),
            _ => json!({"ReturnCode": 10, "ReturnMessage": "no guests today"}),
        })
        .await;
        let failed_ago = |secs| SystemTime::now() - Duration::from_secs(secs);

        // Inside the cooldown nothing is asked.
        *last_auth_fail_at().lock().unwrap() = Some(failed_ago(0));
        let err = get_credentials(false).await.unwrap_err();
        assert!(err.contains("Divoom cloud auth unavailable"), "{err}");
        assert_eq!(cloud.take_requests(), [""; 0], "asked inside the cooldown");
        // Past it, one guest sign-in, and its refusal is what the caller sees.
        *last_auth_fail_at().lock().unwrap() = Some(failed_ago(AUTH_FAIL_COOLDOWN_SECS + 10));
        let err = get_credentials(false).await.unwrap_err();
        assert!(err.contains("RC=10"), "{err}");
        let one_sign_in = ["APP/GetServerUTC", "User/NewGuest"];
        assert_eq!(cloud.take_requests(), one_sign_in);
        // That failure starts the next cooldown.
        let err = get_credentials(false).await.unwrap_err();
        assert!(err.contains("Divoom cloud auth unavailable"), "{err}");
        assert_eq!(cloud.take_requests(), [""; 0], "asked again at once");
    }
}
