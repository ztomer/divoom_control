//! The Mac's own battery, read from `IOKit`'s power-source list
//! (DV.SPAWNPMSET).
//!
//! This used to start `pmset -g batt` and take the digits before the first
//! `%`: a process for every frame of the system monitor, and 100 percent when
//! it could not be started. `IOKit` is where `pmset` itself reads the number.

use objc2_core_foundation::{CFBoolean, CFDictionary, CFNumber, CFRetained, CFString, CFType};
use objc2_io_kit::{
    kIOPSCurrentCapacityKey, kIOPSInternalBatteryType, kIOPSIsPresentKey, kIOPSMaxCapacityKey,
    kIOPSTypeKey, IOPSCopyPowerSourcesInfo, IOPSCopyPowerSourcesList,
    IOPSGetPowerSourceDescription,
};
use std::ffi::CStr;

/// What one power source says about itself. A key it does not carry is `None`.
#[derive(Clone, Debug, Default)]
struct PowerSource {
    kind: Option<String>,
    present: Option<bool>,
    current: Option<i64>,
    max: Option<i64>,
}

/// Charge of the built-in battery in percent, or `None` when this Mac has none
/// or did not say. Never a stand-in number: 100 reads as "full".
pub(crate) fn percent() -> Option<u8> {
    percent_of(&power_sources()?)
}

/// A UPS is a power source too, and is not this Mac's battery.
fn percent_of(sources: &[PowerSource]) -> Option<u8> {
    let internal = kIOPSInternalBatteryType.to_str().ok()?;
    let battery = sources
        .iter()
        .find(|s| s.kind.as_deref() == Some(internal) && s.present != Some(false))?;
    let (current, max) = (battery.current?, battery.max?);
    if max <= 0 || current < 0 {
        return None;
    }
    // A gauge can report a little over its own maximum; that is full.
    u8::try_from(current.min(max).checked_mul(100)? / max).ok()
}

/// Every power source, or `None` when `IOKit` hands out no list.
fn power_sources() -> Option<Vec<PowerSource>> {
    let info = IOPSCopyPowerSourcesInfo()?;
    // SAFETY: `info` is the blob `IOPSCopyPowerSourcesInfo` returned, not NULL,
    // and it outlives the call. The list is a Copy result; `CFRetained`
    // releases it.
    let list = unsafe { IOPSCopyPowerSourcesList(Some(&info)) }?;
    // SAFETY: the list is documented as an array of `CFTypeRef`.
    let list = unsafe { list.cast_unchecked::<CFType>() };
    let sources = list
        .iter()
        .filter_map(|source| {
            // SAFETY: `info` is the blob the list was made from and `source`
            // is one of its entries. The description belongs to `info`; the
            // binding retains it, so it cannot die before `describe` is done.
            let dict = unsafe { IOPSGetPowerSourceDescription(Some(&info), Some(&source)) }?;
            Some(describe(&dict))
        })
        .collect();
    Some(sources)
}

fn describe(dict: &CFDictionary) -> PowerSource {
    // SAFETY: `IOPSKeys.h` defines every key of a description as a CFString,
    // and every value is some CF object; each is downcast before it is used.
    let dict = unsafe { dict.cast_unchecked::<CFString, CFType>() };
    let value = |key: &CStr| -> Option<CFRetained<CFType>> {
        dict.get(&CFString::from_str(key.to_str().ok()?))
    };
    let number = |key| value(key)?.downcast_ref::<CFNumber>()?.as_i64();
    PowerSource {
        kind: value(kIOPSTypeKey)
            .and_then(|v| v.downcast_ref::<CFString>().map(ToString::to_string)),
        present: value(kIOPSIsPresentKey)
            .and_then(|v| v.downcast_ref::<CFBoolean>().map(CFBoolean::as_bool)),
        current: number(kIOPSCurrentCapacityKey),
        max: number(kIOPSMaxCapacityKey),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn source(kind: &str, current: i64, max: i64) -> PowerSource {
        PowerSource {
            kind: Some(kind.to_string()),
            present: Some(true),
            current: Some(current),
            max: Some(max),
        }
    }

    #[test]
    fn the_charge_is_the_built_in_batterys_or_nothing() {
        let battery = source("InternalBattery", 57, 100);
        let ups = source("UPS", 80, 100);
        let absent = PowerSource {
            present: Some(false),
            ..battery.clone()
        };
        let unsaid = PowerSource {
            current: None,
            ..battery.clone()
        };
        for (what, sources, percent) in [
            ("no power source", vec![], None),
            ("one battery", vec![battery.clone()], Some(57)),
            (
                "a UPS before the battery",
                vec![ups.clone(), battery],
                Some(57),
            ),
            ("a UPS only", vec![ups], None),
            ("a battery that is not there", vec![absent], None),
            ("a battery that gives no charge", vec![unsaid], None),
            (
                "a maximum of 0",
                vec![source("InternalBattery", 0, 0)],
                None,
            ),
            (
                "a charge below 0",
                vec![source("InternalBattery", -1, 100)],
                None,
            ),
            (
                "a flat battery",
                vec![source("InternalBattery", 0, 100)],
                Some(0),
            ),
            (
                "a maximum in mAh",
                vec![source("InternalBattery", 2600, 5200)],
                Some(50),
            ),
            (
                "105 of 100",
                vec![source("InternalBattery", 105, 100)],
                Some(100),
            ),
        ] {
            assert_eq!(percent_of(&sources), percent, "{what}");
        }
    }

    /// A description as `IOKit` builds one, read by its real keys.
    #[test]
    fn a_description_is_read_by_iokits_own_keys() {
        let keys =
            ["Type", "Is Present", "Current Capacity", "Max Capacity"].map(CFString::from_str);
        let kind = CFString::from_str("InternalBattery");
        let (current, max) = (CFNumber::new_i64(57), CFNumber::new_i64(100));
        let values: [&CFType; 4] = [&kind, CFBoolean::new(true), &current, &max];
        let dict = CFDictionary::from_slices(&keys.each_ref().map(|k| &**k), &values);
        let read = describe(dict.as_opaque());
        assert_eq!(read.present, Some(true));
        assert_eq!(percent_of(&[read]), Some(57));
        let nothing = describe(CFDictionary::<CFString, CFType>::empty().as_opaque());
        assert_eq!(percent_of(&[nothing]), None);
    }
}
