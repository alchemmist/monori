use mfk::{Session, calculate};
use serde_json::{Value, json};

fn snapshot() -> Value {
    json!({
        "accounts": [
            {"id":1,"type":"savings","openingBalance":5000,"openingDate":"2026-01-01"},
            {"id":2,"type":"savings","offBudget":true,"openingBalance":10000,"openingDate":"2026-01-01"},
            {"id":3,"type":"cash","offBudget":true,"openingBalance":0}
        ],
        "groups":[{"id":1,"kind":"income"},{"id":2,"kind":"expense"}],
        "categories":[{"id":1,"groupId":1},{"id":2,"groupId":2}],
        "budgets":[{"categoryId":2,"year":2026,"month":1,"amount":500}],
        "transactions":[],"transfers":[]
    })
}

fn project(snapshot: &Value) -> Value {
    let session =
        Session::load(&json!({"floor":"2026-01","snapshot":snapshot}).to_string()).unwrap();
    serde_json::from_str(
        &session.execute(
            &json!({"project":{
                "from":"2026-01","as_of":"2026-02-28","known_at":"2026-02-28"
            }})
            .to_string(),
        ),
    )
    .unwrap()
}

#[test]
fn tracking_openings_and_activity_stay_out_of_budget() {
    let mut input = snapshot();
    input["transactions"] = json!([
        {"id":1,"accountId":2,"amount":1000,"date":"2026-01-02","categoryId":1},
        {"id":2,"accountId":2,"amount":-200,"date":"2026-01-03","categoryId":2},
        {"id":3,"accountId":2,"amount":50,"date":"2026-02-03","refundOfId":2,"categoryId":2},
        {"id":4,"accountId":2,"amount":75,"date":"2026-02-04","source":"adjustment"}
    ]);
    let output = project(&input);
    let baseline = project(&snapshot());
    assert!(output["effects"]["budget"].is_object(), "{output}");
    assert_eq!(output["effects"]["budget"], baseline["effects"]["budget"]);
    assert_eq!(
        output["effects"]["analytics"],
        baseline["effects"]["analytics"]
    );
    let balances: Value = serde_json::from_str(&calculate(
        &json!({"balances":{"snapshot":input}}).to_string(),
    ))
    .unwrap();
    assert_eq!(balances["value"]["2"]["accepted"], "10925");
    let openings: Value = serde_json::from_str(&calculate(
        &json!({"openings":{"snapshot":input,"floor":"2026-01"}}).to_string(),
    ))
    .unwrap();
    assert_eq!(openings["value"], json!({"2026-1":"5000"}));
}

#[test]
fn removing_tracking_accounts_preserves_referential_integrity() {
    let input = snapshot();
    let session = Session::load(&json!({"floor":"2026-01","snapshot":input}).to_string()).unwrap();
    let remove = |id: &str| -> Value {
        serde_json::from_str(
            &session.execute(
                &json!({"apply":{
                    "commands":[{"remove_account":id}],
                    "context":{"from":"2026-01","known_at":"2026-01-31","as_of":"2026-01-31"}
                }})
                .to_string(),
            ),
        )
        .unwrap()
    };
    let result = remove("3");
    assert_eq!(
        result["state"]["tracking_accounts"],
        json!(["2"]),
        "{result}"
    );
    assert_eq!(result["state"]["accounts"], json!(["1", "2"]));
    assert_eq!(remove("2")["error"]["code"], "missing_account");
}

#[test]
fn transfers_cross_the_budget_boundary_without_changing_total_cash() {
    let mut input = snapshot();
    input["transactions"] = json!([
        {"id":1,"accountId":1,"amount":-500,"date":"2026-01-02","categoryId":2,"transferId":"a","source":"transfer"},
        {"id":2,"accountId":2,"amount":500,"date":"2026-01-02","transferId":"a","source":"transfer"},
        {"id":3,"accountId":2,"amount":-100,"date":"2026-02-01","transferId":"b","source":"transfer"},
        {"id":4,"accountId":1,"amount":100,"date":"2026-02-01","categoryId":1,"transferId":"b","source":"transfer"},
        {"id":5,"accountId":2,"amount":-200,"date":"2026-02-03","transferId":"c","source":"transfer"},
        {"id":6,"accountId":3,"amount":200,"date":"2026-02-03","transferId":"c","source":"transfer"}
    ]);
    input["transfers"] = json!([
        {"outTxId":1,"inTxId":2,"origin":"manual"},
        {"outTxId":3,"inTxId":4,"origin":"manual"},
        {"outTxId":5,"inTxId":6,"origin":"manual"}
    ]);
    let workbook: Value =
        serde_json::from_str(&calculate(&json!({"workbook":input}).to_string())).unwrap();
    assert_eq!(
        workbook["value"]["totals"]["2026"],
        json!({"1":"100","2":"-500"})
    );
    let output = project(&input);
    assert!(output.get("error").is_none(), "{output}");
    assert_eq!(output["effects"]["ledger"]["bank"], "15000");
    let mut equivalent = snapshot();
    equivalent["accounts"] = json!([equivalent["accounts"][0].clone()]);
    equivalent["transactions"] = json!([
        {"id":1,"accountId":1,"amount":-500,"date":"2026-01-02","categoryId":2},
        {"id":4,"accountId":1,"amount":100,"date":"2026-02-01","categoryId":1}
    ]);
    assert_eq!(
        output["effects"]["budget"],
        project(&equivalent)["effects"]["budget"]
    );
    let balances: Value = serde_json::from_str(&calculate(
        &json!({"balances":{"snapshot":input}}).to_string(),
    ))
    .unwrap();
    assert_eq!(balances["value"]["1"]["accepted"], "4600");
    assert_eq!(balances["value"]["2"]["accepted"], "10200");
    assert_eq!(balances["value"]["3"]["accepted"], "200");
    for i in 0..4 {
        input["transactions"][i]["hidden"] = json!(true);
    }
    assert_eq!(
        project(&input)["effects"]["budget"],
        project(&snapshot())["effects"]["budget"]
    );
    input["transactions"][0]["categoryId"] = Value::Null;
    assert!(Session::load(&json!({"floor":"2026-01","snapshot":input}).to_string()).is_err());
}
