use jni::{
    JNIEnv,
    objects::{JByteArray, JObject},
    sys::jbyteArray,
};

use serde::Deserialize;
use serde_json::{Value, json, value::RawValue};

// Borrow the snapshot verbatim. Building and cloning a serde_json::Value
// per ledger row here would retain several full copies alongside MFK.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Batch<'a> {
    version: u32,
    #[serde(borrow)]
    snapshot: Option<&'a RawValue>,
    context: Option<Value>,
    split: Option<Value>,
    distribute: Option<Value>,
    trend: Option<Value>,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Counts {
    transactions_total: usize,
    transactions: Vec<serde::de::IgnoredAny>,
}

// One call per revision/period. Never retain a handle across account changes.
fn calculate(bytes: &[u8]) -> String {
    let invalid = || json!({"error":{"code":"invalid_request"}}).to_string();
    let Ok(batch) = serde_json::from_slice::<Batch>(bytes) else {
        return invalid();
    };
    if batch.version != 1 {
        return json!({"error":{"code":"unsupported_version"}}).to_string();
    }
    if let Some(split) = batch.split {
        return mfk::calculate(&json!({"split":split}).to_string());
    }
    let (Some(snapshot), Some(context)) = (batch.snapshot, batch.context) else {
        return invalid();
    };
    let Ok(counts) = serde_json::from_str::<Counts>(snapshot.get()) else {
        return invalid();
    };
    if counts.transactions_total != counts.transactions.len() {
        return json!({"error":{"code":"incomplete_snapshot"}}).to_string();
    }
    if let Some(distribution) = batch.distribute {
        let input = json!({"snapshot":snapshot,"floor":context["from"]});
        let preview = json!({"preview":{"context":context,"compact":true,
            "commands":[{"distribute":distribution}]}});
        return match mfk::Session::load(&input.to_string()) {
            Ok(session) => session.execute(&preview.to_string()),
            Err(error) => error,
        };
    }
    let balances = mfk::calculate(&format!(r#"{{"balances":{{"snapshot":{snapshot}}}}}"#));
    let mut trend = "null".to_owned();
    let report =
        match mfk::Session::load(&format!(r#"{{"snapshot":{snapshot},"floor":"0001-01"}}"#)) {
            Ok(session) => {
                if let Some(range) = batch.trend {
                    trend = session.execute(&json!({"analytics":range}).to_string());
                }
                session.execute(&json!({"project":context}).to_string())
            }
            Err(error) => error,
        };
    format!(r#"{{"balances":{balances},"report":{report},"trend":{trend}}}"#)
}

#[unsafe(no_mangle)]
pub extern "system" fn Java_io_monori_app_Kernel_calculate(
    env: JNIEnv,
    _: JObject,
    input: JByteArray,
) -> jbyteArray {
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let bytes = env.convert_byte_array(input).ok()?;
        let result = calculate(&bytes);
        Some(
            env.byte_array_from_slice(result.as_bytes())
                .ok()?
                .into_raw(),
        )
    }))
    .ok()
    .flatten()
    .unwrap_or(std::ptr::null_mut())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn batch() -> Value {
        json!({"version":1,"context":{"from":"2025-12","through":"2026-02","known_at":"9999-12-31","as_of":"9999-12-31"},
        "snapshot":{"accounts":[{"id":1,"currency":"RUB","openingBalance":10000,"openingDate":"2025-12-01"}],
        "groups":[{"id":1,"kind":"expense"}],"categories":[{"id":1,"groupId":1}],
        "budgets":[{"categoryId":1,"year":2025,"month":12,"amount":500}],
        "transactionsTotal":2,"transactions":[
        {"id":1,"accountId":1,"amount":-800,"categoryId":1,"date":"2026-01-15","description":"Кофе"},
        {"id":2,"accountId":1,"amount":100,"categoryId":1,"date":"2026-02-01","refundOfId":1}]}})
    }
    fn run(input: &Value) -> Value {
        serde_json::from_str(&calculate(&serde_json::to_vec(input).unwrap())).unwrap()
    }
    #[test]
    fn invalid_then_refund() {
        assert!(calculate(&[255]).contains("invalid_request"));
        let output = run(&batch());
        assert_eq!(
            output["balances"]["value"]["1"]["accepted"], "9300",
            "{output}"
        );
        let months = &output["report"]["effects"]["budget"]["months"];
        assert_eq!(
            months["2026-01"]["categories"]["1"]["balance"], "-200",
            "{output}"
        );
        assert_eq!(months["2026-02"]["inflow"], "0");
    }
    #[test]
    fn partial_and_mixed() {
        let mut b = batch();
        b["snapshot"]["transactionsTotal"] = json!(3);
        assert_eq!(run(&b)["error"]["code"], "incomplete_snapshot");
        let mut b = batch();
        b["snapshot"]["accounts"]
            .as_array_mut()
            .unwrap()
            .push(json!({"id":2,"currency":"USD"}));
        assert_eq!(run(&b)["report"]["error"]["code"], "currency_mismatch");
    }

    #[test]
    fn direct_projection_parity() {
        let mut b = batch();
        let s = &mut b["snapshot"];
        s["accounts"][0]["openingBalance"] = json!(9007199254740991i64);
        s["transactions"].as_array_mut().unwrap().push(json!({"id":3,"amount":-500,"date":"2026-02-02","hidden":true,"categoryId":1,"accountId":1}));
        s["transactionsTotal"] = json!(3);
        let session =
            mfk::Session::load(&json!({"snapshot":s,"floor":"0001-01"}).to_string()).unwrap();
        let output = run(&b);
        let direct: Value =
            serde_json::from_str(&session.execute(&json!({"project":b["context"]}).to_string()))
                .unwrap();
        assert_eq!(output["report"], direct);
        assert_eq!(
            output["balances"]["value"]["1"]["accepted"],
            "9007199254740291"
        );
    }
    #[test]
    fn unsupported_version() {
        assert_eq!(
            run(&json!({"version":2}))["error"]["code"],
            "unsupported_version"
        );
    }
}
