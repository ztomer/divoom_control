//! `interval_s`: how many seconds apart a live job's frames are.
//!
//! It was accepted and dropped, so a job asked for one frame a second drew one
//! every five and nothing said so. The system monitor takes it; every other
//! kind has a pace of its own (a weather service is not asked each second) and
//! refuses it.

use std::time::Duration;

use serde_json::Value;

use crate::protocol::{CodedError, ErrorCode};

const KEY: &str = "interval_s";
const SYSMON_DEFAULT: Duration = Duration::from_secs(5);

fn refusal(why: impl Into<String>) -> CodedError {
    CodedError::new(ErrorCode::BadRequest, why)
}

/// The job's params with an `interval_s` that stood beside them moved in.
pub(crate) fn into_params(args: &Value, mut params: Value) -> Result<Value, CodedError> {
    let Some(asked) = args.get(KEY) else {
        return Ok(params);
    };
    let Some(fields) = params.as_object_mut() else {
        return Err(refusal("params must be an object"));
    };
    if fields.insert(KEY.to_string(), asked.clone()).is_some() {
        return Err(refusal(
            "interval_s is given twice: beside params and inside them",
        ));
    }
    Ok(params)
}

/// The system monitor's pace: what was asked for, or five seconds.
pub(super) fn of_sysmon(params: &Value) -> Result<Duration, CodedError> {
    let Some(asked) = params.get(KEY) else {
        return Ok(SYSMON_DEFAULT);
    };
    asked
        .as_f64()
        .filter(|seconds| (1.0..=3600.0).contains(seconds))
        .map(Duration::from_secs_f64)
        .ok_or_else(|| {
            refusal(format!(
                "interval_s must be a number of seconds from 1 to 3600 (got {asked})"
            ))
        })
}

/// Refuse an `interval_s` for a kind that keeps its own pace.
pub(super) fn refuse_for(kind: &str, params: &Value) -> Result<(), CodedError> {
    if params.get(KEY).is_some() {
        return Err(refusal(format!(
            "only sysmon takes interval_s; {kind} keeps its own pace"
        )));
    }
    Ok(())
}
