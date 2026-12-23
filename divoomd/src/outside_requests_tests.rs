//! Each request to a server outside this machine asks the path it is meant to
//! and hands back what came (DV.TESTCLOUDREAL). The servers are stand-ins.

use std::path::PathBuf;
use std::process::Command;

use serde_json::{json, Value};

use crate::cloud::DivoomCredentials;
use crate::outside::{url, Server};
use crate::outside_tests::FakeServer;

/// A signed-in home with a registered virtual device, held until dropped:
/// `HOME` belongs to the whole process.
struct SignedIn {
    _home: tempfile::TempDir,
    _lock: tokio::sync::MutexGuard<'static, ()>,
}

async fn signed_in() -> SignedIn {
    let lock = crate::cloud::TEST_MUTEX
        .get_or_init(|| tokio::sync::Mutex::new(()))
        .lock()
        .await;
    let home = tempfile::TempDir::new().unwrap();
    std::env::set_var("HOME", home.path());
    crate::cloud_store::save_cache(&DivoomCredentials {
        token: 11,
        user_id: 22,
        email: "someone@example.com".to_string(),
        utc: 1_700_000_000,
    })
    .unwrap();
    let conf: PathBuf = home.path().join(".config").join("divoom-control");
    let device = json!({"BluetoothDeviceId": 33, "DevicePassword": 44});
    std::fs::write(conf.join("virtual_device.json"), device.to_string()).unwrap();
    SignedIn {
        _home: home,
        _lock: lock,
    }
}

/// The vendor's API as far as these tests ask it: every list has one entry
/// that names the path it came from.
fn vendor(path: &str) -> Value {
    let list = match path {
        "GetCategoryFileListV2" | "Playlist/GetMyImageList" => "FileList",
        "Weather/SearchCity" => "CityList",
        "AidSleep/GetAllList" => "SleepList",
        "Channel/GetDialType" => "DialTypeList",
        "Channel/GetDialList" => "DialList",
        "Photo/GetAlbumList" => "AlbumList",
        "Playlist/GetMyList" => "PlayList",
        "Channel/StoreClockGetClassify" => {
            return json!({"ReturnCode": 0, "ClassifyList": [{"ClassifyId": 5, "ClassifyName": "New"}]})
        }
        "Channel/StoreClockGetList" => {
            return json!({"ReturnCode": 0, "ClockList": [{"ClockId": 998, "ClockName": "Face"}]})
        }
        other => return json!({"ReturnCode": 1, "ReturnMessage": format!("no {other} here")}),
    };
    json!({"ReturnCode": 0, list: [path]})
}

#[tokio::test]
async fn every_cloud_list_asks_its_own_path() {
    let _home = signed_in().await;
    let cloud = FakeServer::start(Server::Cloud, vendor).await;
    let of = |path: &str| json!([path]);

    let (gallery, _) = crate::cloud_category::fetch_gallery(18, 5, 1, 0)
        .await
        .unwrap();
    assert_eq!(gallery["ReturnCode"], 0, "{gallery}");
    assert_eq!(cloud.take_requests(), ["GetCategoryFileListV2"]);

    for (path, got) in [
        (
            "GetCategoryFileListV2",
            crate::cloud_category::get_category_file_list(18, 5).await,
        ),
        (
            "Weather/SearchCity",
            crate::cloud_category::search_weather_city("Oslo").await,
        ),
        (
            "AidSleep/GetAllList",
            crate::cloud_category::fetch_aid_sleep_list(0, 5, 1).await,
        ),
        (
            "Channel/GetDialType",
            crate::cloud_dials::get_dial_types().await,
        ),
        (
            "Channel/GetDialList",
            crate::cloud_dials::get_dial_list("Social", 1).await,
        ),
        (
            "Photo/GetAlbumList",
            crate::cloud_photo::get_photo_albums().await,
        ),
        (
            "Playlist/GetMyList",
            crate::cloud_playlist::get_my_playlists(5, 1).await,
        ),
        (
            "Playlist/GetMyImageList",
            crate::cloud_playlist::get_playlist_images(7, 5, 1).await,
        ),
    ] {
        assert_eq!(got, Ok(of(path)), "{path}");
    }
    assert_eq!(
        cloud.take_requests(),
        [
            "GetCategoryFileListV2",
            "Weather/SearchCity",
            "AidSleep/GetAllList",
            "Channel/GetDialType",
            "Channel/GetDialList",
            "Photo/GetAlbumList",
            "Playlist/GetMyList",
            "Playlist/GetMyImageList",
        ]
    );

    let faces = crate::cloud_dials::store_clock_faces(5, 1).await.unwrap();
    assert_eq!(faces[0]["clock_id"], 998, "{faces}");
    assert_eq!(faces[0]["category"], "New", "{faces}");
    assert_eq!(
        cloud.take_requests(),
        ["Channel/StoreClockGetClassify", "Channel/StoreClockGetList"]
    );
}

#[tokio::test]
async fn a_cloud_file_comes_from_the_file_host_by_its_id() {
    let files = FakeServer::start(Server::Files, |path| json!({ "body of": path })).await;
    let body = crate::sync_artwork::download_cloud_file("group1/M00/a.bin")
        .await
        .unwrap();
    assert_eq!(body, br#"{"body of":"group1/M00/a.bin"}"#);
    assert_eq!(files.take_requests(), ["group1/M00/a.bin"]);
}

#[tokio::test]
async fn weather_and_quotes_ask_their_own_provider() {
    let client = reqwest::Client::new();
    let weather = FakeServer::start(
        Server::Weather,
        |_| json!({"current_condition": [{"temp_C": "7", "weatherCode": "113"}]}),
    )
    .await;
    let quotes = FakeServer::start(Server::Quotes, |_| {
        json!({"chart": {"result": [{"meta":
            {"regularMarketPrice": 12.5, "chartPreviousClose": 10.0}}]}})
    })
    .await;

    let now = crate::weather::fetch(&client, "Oslo").await.unwrap();
    assert_eq!(now.temperature_c, 7);
    assert_eq!(weather.take_requests(), ["Oslo?format=j1"]);
    let quote = crate::render_widget::fetch_quote(&client, "ABC")
        .await
        .unwrap();
    assert!((quote.change - 2.5).abs() < f64::EPSILON);
    assert_eq!(quotes.take_requests(), ["v8/finance/chart/ABC"]);
}

/// Two addresses are read at run time, not fixed: a panel's and the owner's
/// alert endpoint. Any stand-in can take their place.
#[tokio::test]
async fn a_panel_and_the_alert_endpoint_are_asked_where_they_are() {
    let _home = signed_in().await;
    let fake = FakeServer::start(Server::Files, |_| json!({"error_code": 0})).await;

    std::env::set_var(crate::owner_alert::PUSH_URL_ENV, url(Server::Files, "me"));
    let told = crate::owner_alert::notify_owner("title", "body", "default").await;
    std::env::remove_var(crate::owner_alert::PUSH_URL_ENV);
    assert_eq!(told, Ok(()));
    assert_eq!(fake.take_requests(), ["me"]);

    // The panel's port is fixed at 9000, which another program here may hold:
    // `/?` ends the stand-in's address, so the rest is only its query.
    let panel = url(Server::Files, "?").replace("http://", "");
    let reply = crate::lan::LanTransport::new(panel, 0)
        .post("Device/GetDeviceTime", None)
        .await;
    assert!(reply.is_ok(), "{reply:?}");
    assert_eq!(fake.take_requests(), ["?:9000/divoom_api"]);
}

/// Set in the child of the test below: ask the real host.
const ASK: &str = "DIVOOMD_TEST_ASKS_OUTSIDE";

/// The refusal ends the process, so a child has to be the one refused. It is
/// this test again, and its guard is what is judged: a request in a task
/// nobody joins must still turn the run red.
#[tokio::test]
async fn a_test_that_asks_a_real_host_ends_red() {
    if std::env::var_os(ASK).is_some() {
        let _ = tokio::spawn(async { url(Server::Weather, "Oslo") }).await;
        return;
    }
    let exe = std::env::current_exe().expect("the test binary has a path");
    let run = Command::new(exe)
        .args([
            "--exact",
            "outside_requests_tests::a_test_that_asks_a_real_host_ends_red",
        ])
        .env(ASK, "1")
        .output()
        .expect("start this test binary");
    let said = String::from_utf8_lossy(&run.stderr);
    assert_eq!(run.status.code(), Some(101), "{said}");
    assert!(
        said.contains("a test asked for https://wttr.in/Oslo"),
        "{said}"
    );
}
