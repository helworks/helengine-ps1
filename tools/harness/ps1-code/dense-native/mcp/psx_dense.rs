//! Experimental read-only route, restricted to an authenticated dense PSX launch.
use emucap::launch::mednafen::{DENSE_BINARY, DENSE_PATCHSET};
use emucap::live::continuity::RuntimeBindingState;
use emucap::live::link::EmulatorLink;
use emucap::live::tools::ToolOutput;
use emucap::mcp_result::{error_result, link_error_result, tool_output_result};
use rmcp::model::CallToolResult;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

use crate::{analysis_surface, args::EmptyArgs, invalid_request_result, Emucap};

pub(super) const METHOD: &str = "psx_dense";

pub(crate) fn available(link: &dyn EmulatorLink) -> bool {
    let caps = link.capabilities();
    let id = &caps.identity;
    id.adapter.as_deref() == Some("mednafen")
        && id.system.as_deref() == Some("psx")
        && id.launch_id.as_deref().is_some_and(|s| !s.is_empty())
        && id.host_build.as_ref().is_some_and(|b| {
            b["patchset_sha256"] == DENSE_PATCHSET && b["binary_sha256"] == DENSE_BINARY
        })
        && caps.methods.iter().any(|m| m == METHOD)
        && caps.features.memory_batch.is_some()
        && link.session_token().is_some_and(|s| !s.is_empty())
        && link.continuity().runtime_binding.state == RuntimeBindingState::Bound
}

fn valid_hex(v: &Value) -> bool {
    v.as_str().is_some_and(|s| {
        s.len() == 64
            && s.bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    })
}

fn valid(v: &Value, launch: &str, frame: u64) -> bool {
    let b = &v["boundary"];
    let epoch = &b["stop_epoch"];
    if v["state"] != "frozen"
        || v["frame"] != frame
        || b["runtime_generation"] != launch
        || b["clocks"] != json!([{"domain":"mednafen.frame","value":frame}])
        || b["memory_mapping_epoch"] != *epoch
        || !epoch
            .as_str()
            .and_then(|s| s.strip_prefix(&format!("f{frame}#s")))
            .is_some_and(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()))
    {
        return false;
    }
    let Some(image) = v.get("image") else {
        return false;
    };
    if frame == 0 {
        if !image.is_null() {
            return false;
        }
    } else if !valid_hex(&image["rgb"])
        || ["width", "height"]
            .iter()
            .any(|k| !image[*k].as_u64().is_some_and(|n| n > 0 && n <= 16384))
    {
        return false;
    }
    let Some(windows) = v["windows"].as_array() else {
        return false;
    };
    let expected = [
        ("cpu", 0x1f80_0000u64, 1024u64),
        ("cpu", 0x1fc0_0000, 524288),
        ("ram", 0, 2097152),
        ("spu", 0, 524288),
        ("gpu", 0, 1048576),
    ];
    if windows.len() != expected.len() || v["memory_bytes"] != 4195328 {
        return false;
    }
    let mut hash = Sha256::new();
    for (w, (name, base, size)) in windows.iter().zip(expected) {
        if w["memory_type"] != name
            || w["address"] != base
            || w["length"] != size
            || !valid_hex(&w["sha256"])
        {
            return false;
        }
        hash.update(format!("{name}:{base}:{size}:").as_bytes());
        let Ok(bytes) = hex::decode(w["sha256"].as_str().unwrap_or("")) else {
            return false;
        };
        hash.update(bytes);
    }
    v["memory_sha256"] == hex::encode(hash.finalize())
}

pub(super) fn execute(server: &Emucap, args: crate::args::RoutedOperationArgs) -> CallToolResult {
    if let Err(reason) = analysis_surface::parse_arguments::<EmptyArgs>(METHOD, args.arguments) {
        return invalid_request_result(reason);
    }
    let mut link = server.link();
    let status = match server.surface_status_with_link(&mut *link) {
        Ok(status) => status,
        Err(error) => return error,
    };
    if let Err(error) = server.validate_routed_operation(
        &status,
        "debug",
        METHOD,
        args.known_capability_revision.as_deref(),
        true,
        super::advertised(&status, METHOD),
    ) {
        return error;
    }
    if !available(&*link)
        || status["state"] != "frozen"
        || status["native_control"]["context"] != "frame_boundary"
        || status["native_control"]["parked"] != true
        || status["native_control"]["valid"] != true
    {
        return error_result("bad_state", "psx_dense requires a managed frozen PSX frame");
    }
    let Some(frame) = status["frame"].as_u64() else {
        return error_result("bad_state", "missing native frame");
    };
    let identity = link.capabilities().identity.clone();
    let launch = identity.launch_id.as_deref().unwrap_or("");
    match link.call(METHOD, json!({})) {
        Err(error) => link_error_result(error),
        Ok(v)
            if available(&*link)
                && link.capabilities().identity == identity
                && valid(&v, launch, frame) =>
        {
            tool_output_result(ToolOutput::Json(v))
        }
        Ok(_) => error_result(
            "bad_state",
            "unverified PSX frame digest or generation change",
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn psx_dense_validates_exact_frame_and_hash() {
        let mut memory = Sha256::new();
        let mut rows = vec![];
        for (name, addr, size) in [
            ("cpu", 528482304, 1024),
            ("cpu", 532676608, 524288),
            ("ram", 0, 2097152),
            ("spu", 0, 524288),
            ("gpu", 0, 1048576),
        ] {
            memory.update(format!("{name}:{addr}:{size}:").as_bytes());
            memory.update([0u8; 32]);
            rows.push(
                json!({"memory_type":name,"address":addr,"length":size,"sha256":"00".repeat(32)}),
            );
        }
        let mut v = json!({"frame":0,"state":"frozen","image":null,"windows":rows,
            "memory_bytes":4195328,"memory_sha256":hex::encode(memory.finalize()),
            "boundary":{"runtime_generation":"x","clocks":[{"domain":"mednafen.frame","value":0}],
            "stop_epoch":"f0#s2","memory_mapping_epoch":"f0#s2"}});
        assert!(valid(&v, "x", 0));
        assert!(!valid(&v, "y", 0));
        assert!(!valid(&v, "x", 1));
        v["frame"] = json!(1);
        v["boundary"]["clocks"][0]["value"] = json!(1);
        for key in ["stop_epoch", "memory_mapping_epoch"] {
            v["boundary"][key] = json!("f1#s3");
        }
        assert!(!valid(&v, "x", 1));
        v["image"] = json!({"width":320,"height":240,"rgb":"01".repeat(32)});
        assert!(valid(&v, "x", 1));
        for key in [
            "/image/rgb",
            "/image/height",
            "/boundary/stop_epoch",
            "/memory_sha256",
            "/windows/2/length",
            "/windows/2/sha256",
            "/boundary/clocks/0/value",
        ] {
            let mut bad = v.clone();
            *bad.pointer_mut(key).unwrap() = Value::Null;
            assert!(!valid(&bad, "x", 1));
        }
    }
}
