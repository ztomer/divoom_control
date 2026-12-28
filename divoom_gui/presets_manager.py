import json
import logging
from pathlib import Path
import configparser
from divoom_gui import settings_backup, store_file
from divoom_lib import divoom_auth
from divoom_lib.panel_id import PanelId
from divoom_lib.utils.atomic_io import atomic_write_text, atomic_write_config  # A1

logger = logging.getLogger("divoom_gui")


class PresetsManagerMixin:
    def _get_presets_file(self) -> Path:
        """Return path to presets.json under the user config directory.
        Migrates presets.json from the local gui folder if needed.
        """
        config_dir = Path.home() / ".config" / "divoom-control"
        config_dir.mkdir(parents=True, exist_ok=True)
        new_path = config_dir / "presets.json"
        old_path = Path(__file__).parent / "presets.json"
        if old_path.exists() and not new_path.exists():
            try:
                atomic_write_text(new_path, old_path.read_text(encoding="utf-8"))
                old_path.unlink()
                logger.info("Migrated presets.json to ~/.config/divoom-control/")
            except Exception as e:
                logger.warning(f"Failed to migrate presets.json: {e}")
        return new_path

    def save_credentials(self, email: str, password: str) -> bool:
        """Hand the account to the daemon, which owns the credential store.

        R72 P1.1. This used to write config.ini itself and then log in through
        `divoom_lib.divoom_auth` -- a full second implementation of a store the
        daemon already has. Both of the hard-won rules that lived here now live
        in `cloud_store::save_config`, where every client gets them:

        * an EMPTY password means "keep the stored one". The settings form never
          re-populates that field, so a plain re-save submits "" -- and
          overwriting with it erased the credential, after which the next token
          expiry degraded the account to a guest login;
        * a re-login is only FORCED when a new password was actually supplied,
          because forcing one without a password falls back to guest.

        The daemon also had to learn not to destroy the rest of config.ini,
        which it did before this round. Moving a duplicate is not safe until the
        survivor is at least as good as what it replaces.
        """
        logger.info(f"GUI Action: Saving cloud credentials for {email}...")
        try:
            client = self._client()
            if client is None:
                logger.error("Cannot save credentials: no daemon available")
                return False
            self.cached_creds = client.save_credentials(email, password)
            return bool(self.cached_creds and self.cached_creds.is_valid())
        except Exception as e:
            logger.error(f"Failed to save credentials: {e}")
            return False

    def load_config(self) -> str:
        logger.info("GUI Action: Loading configurations...")
        try:
            from divoom_client.daemon_config import DEFAULT_SCAN_TIMEOUT, DEFAULT_SCAN_LIMIT

            default_timeout, default_limit = int(DEFAULT_SCAN_TIMEOUT), DEFAULT_SCAN_LIMIT
            config_file = Path.home() / ".config" / "divoom-control" / "config.ini"
            cfg = configparser.ConfigParser()
            email = ""
            timeout = default_timeout
            limit = default_limit
            lan_ip = ""

            last_connected_device = ""
            last_detected_count = 0

            # Per-field int coercion that degrades to the default instead of
            # throwing: a single non-numeric field (corrupt/hand-edited
            # config.ini) used to escape to the outer except and return {} —
            # wiping email, slots, devices and cloud status along with it.
            def _safe_int(value: str, default: int) -> int:
                try:
                    return int(value)
                except TypeError, ValueError:
                    return default

            if config_file.exists():
                cfg.read(config_file)
                email = cfg.get("divoom", "email", fallback="")
                timeout = _safe_int(cfg.get("gui", "timeout", fallback=str(default_timeout)), default_timeout)
                limit = _safe_int(cfg.get("gui", "limit", fallback=str(default_limit)), default_limit)
                last_connected_device = cfg.get("gui", "last_connected_device", fallback="")
                last_detected_count = _safe_int(cfg.get("gui", "last_detected_count", fallback="0"), 0)
                lan_ip = cfg.get("lan", "device_ip", fallback="")

            presets_file = self._get_presets_file()
            raw_slots = store_file.load(presets_file).get("_last_active_slots_")
            # Drop stale/placeholder slots (null value, missing name, or the
            # mock "AA:BB:CC:DD:EE:FF" address) so the canvas never shows an
            # "undefined" device.
            slots = {
                mac: s
                for mac, s in (raw_slots if isinstance(raw_slots, dict) else {}).items()
                if isinstance(s, dict) and s.get("name") and mac and mac != "AA:BB:CC:DD:EE:FF"
            }
            cached_devices = store_file.load(presets_file.with_name("discovered_devices.json"))

            cloud_connected = False
            cloud_email = ""
            cloud_password_store = ""
            # R72 P1.1: ask the DAEMON for its cached login, here rather than at
            # startup. Cache-only on purpose -- `get_cached_credentials` cannot
            # go to the network, so opening Settings never blocks behind a cloud
            # round trip. A failure just means "not signed in yet".
            if self.cached_creds is None:
                try:
                    client = self._client()
                    if client is not None:
                        self.cached_creds = client.get_cached_credentials()
                except Exception as exc:
                    logger.debug("cached credentials unavailable: %s", exc)
            if self.cached_creds and self.cached_creds.is_valid():
                cloud_connected = True
                cloud_email = (
                    self.cached_creds.email
                    if (hasattr(self.cached_creds, "email") and self.cached_creds.email)
                    else email
                )
                cloud_password_store = getattr(self.cached_creds, "password_store", "") or ""

            return json.dumps(
                {
                    "email": email,
                    "timeout": timeout,
                    "limit": limit,
                    "last_connected_device": last_connected_device,
                    "slots": slots,
                    "lan_ip": lan_ip,
                    "devices": cached_devices,
                    "cloud_connected": cloud_connected,
                    "cloud_email": cloud_email,
                    "cloud_password_store": cloud_password_store,
                    "last_detected_count": last_detected_count,
                }
            )
        except Exception as e:
            logger.error(f"Failed to load config: {e}")
            return json.dumps({})

    def load_lan_devices(self) -> str:
        """The saved Wi-Fi panels for the page: each address, and whether a
        token is saved for it. A row from before addresses were checked can
        hold a text that is none; it is marked ``unusable``. The token itself
        stays in presets.json; the one thing that needs it is the connect
        (`ScannerMixin._lan_token_for`)."""
        logger.info("GUI Action: Loading LAN devices...")
        try:
            devices = store_file.load(self._get_presets_file()).get("lan_devices") or []
            return json.dumps(
                [
                    {"ip": d.get("ip"), "token_saved": bool(d.get("token"))}
                    | ({} if PanelId.parse(f"LAN:{d.get('ip')}") else {"unusable": True})
                    for d in devices
                ]
            )
        except Exception as e:
            logger.error(f"Failed to load LAN devices: {e}")
            return json.dumps([])

    def add_lan_device(self, ip: str, token: int) -> str:
        """Save a Wi-Fi panel, and answer what that did: "added", "corrected"
        (a saved panel got another token), "kept" (nothing to change), or ""
        when it was not saved (``get_last_lan_error`` says why). The page sends
        0 for an empty token field, so 0 never replaces a saved token."""
        logger.info(f"GUI Action: Adding LAN device ip={ip} ({'token given' if token else 'no token'})...")
        self._last_lan_error = ""
        if PanelId.parse(f"LAN:{ip}") is None:
            logger.warning("Not saved as a Wi-Fi panel: %r is not an IPv4 address", ip)
            self._last_lan_error = "it is not an IPv4 address like 192.168.1.42."
            return ""
        done = "added"
        try:

            def add(presets: dict) -> dict:
                nonlocal done
                devices = presets.get("lan_devices") or []
                saved = [d for d in devices if d.get("ip") == ip]
                if not saved:
                    devices.append({"ip": ip, "token": token})
                elif token and any(d.get("token") != token for d in saved):
                    done = "corrected"
                    for d in saved:
                        d["token"] = token
                else:
                    done = "kept"
                return {**presets, "lan_devices": devices}

            store_file.change(self._get_presets_file(), add)
            return done
        except Exception as e:
            logger.error(f"Failed to add LAN device: {e}")
            self._last_lan_error = "the settings file could not be written. Try again."
            return ""

    def get_last_lan_error(self) -> str:
        """Why the last ``add_lan_device`` saved nothing, for the page."""
        return getattr(self, "_last_lan_error", "")

    def delete_lan_device(self, ip: str) -> bool:
        logger.info(f"GUI Action: Deleting LAN device ip={ip}...")
        try:

            def delete(presets: dict) -> dict:
                devices = presets.get("lan_devices") or []
                return {**presets, "lan_devices": [d for d in devices if d.get("ip") != ip]}

            store_file.change(self._get_presets_file(), delete)
            return True
        except Exception as e:
            logger.error(f"Failed to delete LAN device: {e}")
            return False

    def store_notes(self) -> str:
        """What the Backup card says about the settings files: a damaged one
        that was kept, or one that cannot be read. Empty when all is well."""
        return json.dumps(store_file.notes(self._get_presets_file().parent))

    def export_settings_dialog(self) -> bool:
        logger.info("Opening save file dialog for settings export...")
        try:
            import webview

            window = getattr(self, "window", None)
            if not window:
                logger.error("No webview window reference available in PresetsManagerMixin.")
                return False

            result = window.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename="divoom_settings_backup.json",
                file_types=("JSON files (*.json)", "All files (*.*)"),
            )

            path = result[0] if isinstance(result, list) else result
            if not path:
                logger.info("Export cancelled by user.")
                return False

            return self._export_settings_to_path(path)
        except Exception as e:
            logger.error(f"Error opening export file dialog: {e}")
            return False

    def _export_settings_to_path(self, path: str) -> bool:
        logger.info(f"Exporting settings to {path}...")
        try:
            settings_backup.export_to(Path(path), Path.home() / ".config" / "divoom-control")
            logger.info("Export completed successfully.")
            return True
        except Exception as e:
            logger.error(f"Failed to export settings: {e}")
            return False

    def import_settings_dialog(self) -> bool:
        logger.info("Opening open file dialog for settings import...")
        try:
            import webview

            window = getattr(self, "window", None)
            if not window:
                logger.error("No webview window reference available in PresetsManagerMixin.")
                return False

            result = window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False, file_types=("JSON files (*.json)", "All files (*.*)")
            )

            path = result[0] if (isinstance(result, list) and len(result) > 0) else result
            if not path:
                logger.info("Import cancelled by user.")
                return False

            return self._import_settings_from_path(path)
        except Exception as e:
            logger.error(f"Error opening import file dialog: {e}")
            return False

    def _import_settings_from_path(self, path: str) -> bool:
        logger.info(f"Importing settings from {path}...")
        try:
            settings_backup.import_from(Path(path), Path.home() / ".config" / "divoom-control")
            logger.info("Import completed successfully.")
            return True
        except Exception as e:
            logger.error(f"Failed to import settings: {e}")
            return False
