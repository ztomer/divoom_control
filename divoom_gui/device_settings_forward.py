# gui/device_settings_forward.py
#
# One-line JS-API forwarding methods for the Device Settings pane, split out of
# gui_api.py to stay under the 500-line house limit. Pure delegation -- no logic
# here; see divoom_gui/api/tools.py for the actual implementations.


class DeviceSettingsForwardMixin:
    def get_hour_type(self, mac: str) -> bool | None:
        return self.tools.get_hour_type(mac)

    def set_hour_type(self, mac: str, is_24h) -> bool:
        return self.tools.set_hour_type(mac, is_24h)

    def get_temp_unit(self, mac: str) -> bool | None:
        return self.tools.get_temp_unit(mac)

    def set_temp_unit(self, mac: str, fahrenheit) -> bool:
        return self.tools.set_temp_unit(mac, fahrenheit)

    def get_auto_power_off(self, mac: str) -> int | None:
        return self.tools.get_auto_power_off(mac)

    def set_auto_power_off(self, mac: str, minutes: int) -> bool:
        return self.tools.set_auto_power_off(mac, minutes)

    def get_low_power(self, mac: str) -> bool | None:
        return self.tools.get_low_power(mac)

    def set_low_power(self, mac: str, on) -> bool:
        return self.tools.set_low_power(mac, on)
