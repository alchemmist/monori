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
                "from":"2026-01","as_of":"2026-02-28","known_at":"2026-02-28","explain":true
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
    assert!(
        result["state"].get("tracking_accounts").is_none(),
        "{result}"
    );
    assert_eq!(
        result["state"]["accounts"],
        json!([{"id":"1","off_budget":false},{"id":"2","off_budget":true}])
    );
    assert_eq!(remove("2")["error"]["code"], "missing_account");
}

#[test]
fn cross_month_transfers_use_the_budget_leg_date_and_preserve_total_cash() {
    let mut input = snapshot();
    input["transactions"] = json!([
        {"id":1,"accountId":1,"amount":-500,"date":"2026-01-02","categoryId":2,"transferId":"a","source":"transfer"},
        {"id":2,"accountId":2,"amount":500,"date":"2026-02-01","transferId":"a","source":"transfer"},
        {"id":3,"accountId":2,"amount":-100,"date":"2026-01-31","transferId":"b","source":"transfer"},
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
    assert!(workbook["value"]["totals"]["2026"].is_null(), "{workbook}");
    let output = project(&input);
    assert!(output.get("error").is_none(), "{output}");
    assert_eq!(output["effects"]["ledger"]["bank"], "15000");
    let mut expected = project(&snapshot());
    let months = &mut expected["effects"]["budget"]["months"];
    months["2026-01"]["available"] = json!("4000");
    months["2026-02"]["available"] = json!("4100");
    assert_eq!(output["effects"]["budget"], expected["effects"]["budget"]);
    assert_eq!(
        output["effects"]["analytics"],
        expected["effects"]["analytics"]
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
    input["transactions"][3]["categoryId"] = Value::Null;
    for i in 0..4 {
        input["transactions"][i]["hidden"] = json!(false);
    }
    assert_eq!(
        project(&input)["effects"]["budget"],
        expected["effects"]["budget"]
    );
    input["accounts"][0]["offBudget"] = json!(true);
    let mut excluded = snapshot();
    excluded["accounts"][0]["offBudget"] = json!(true);
    assert_eq!(
        project(&input)["effects"]["budget"],
        project(&excluded)["effects"]["budget"]
    );
}

#[test]
fn workbook_ignores_legacy_categories_on_all_transfers() {
    let mut input = snapshot();
    input["transactions"] = json!([
        {"id":1,"accountId":1,"amount":-50,"date":"2026-01-01","categoryId":2,"transferId":"a"},
        {"id":2,"accountId":2,"amount":50,"date":"2026-01-01","transferId":"a"},
        {"id":3,"accountId":2,"amount":-20,"date":"2026-01-02","categoryId":2,"transferId":"b"},
        {"id":4,"accountId":3,"amount":20,"date":"2026-01-02","transferId":"b"}
    ]);
    input["transfers"] = json!([{"outTxId":1,"inTxId":2},{"outTxId":3,"inTxId":4}]);
    let workbook: Value =
        serde_json::from_str(&calculate(&json!({"workbook":input}).to_string())).unwrap();
    assert_eq!(workbook["value"]["totals"], json!({}));
}

#[test]
fn legacy_activity_indexes_transactions_not_budget_allocations() {
    let mut input = snapshot();
    input["transactions"] = json!([
        {"id":1,"accountId":2,"amount":-20,"date":"2026-01-02","categoryId":2},
        {"id":2,"accountId":1,"amount":-50,"date":"2026-01-03","categoryId":2,"transferId":"a"},
        {"id":3,"accountId":2,"amount":50,"date":"2026-01-03","transferId":"a"}
    ]);
    input["transfers"] = json!([{"outTxId":2,"inTxId":3}]);
    let index: Value =
        serde_json::from_str(&calculate(&json!({"activity":input}).to_string())).unwrap();
    assert_eq!(index["value"], json!({"2026-1-2":"-20"}));
    let effects = &project(&input)["effects"];
    let step = effects["derivation"]
        .as_array()
        .unwrap()
        .iter()
        .find(|step| step["rule"] == "B1" && step["period"] == "2026-01")
        .unwrap();
    assert_eq!(step["transfers"], "-50");
    assert_eq!(step["income"], "0");
    assert_eq!(step["available"], "4450");
    assert_eq!(effects["budget"]["months"]["2026-01"]["available"], "4450");
}

#[test]
fn incoming_transfer_increases_available_but_not_income() {
    let mut input = snapshot();
    input["transactions"] = json!([
        {"id":1,"accountId":1,"amount":30,"date":"2026-02-01","categoryId":1},
        {"id":2,"accountId":2,"amount":-50,"date":"2026-01-31","transferId":"a"},
        {"id":3,"accountId":1,"amount":50,"date":"2026-02-01","categoryId":1,"transferId":"a"}
    ]);
    input["transfers"] = json!([{"outTxId":2,"inTxId":3}]);
    let months = &project(&input)["effects"]["budget"]["months"];
    assert_eq!(months["2026-01"]["income"], "0");
    assert_eq!(months["2026-02"]["income"], "30");
    assert_eq!(months["2026-02"]["available"], "4580");
}

fn raw_state() -> Value {
    json!({
        "currency":"RUB","accounts":["included"],
        "groups":{"income":"income","expense":"expense"},
        "categories":[{"id":"income","group":"income"},{"id":"expense","group":"expense"}],
        "facts":[{
            "movement":{"id":"opening","account":"included","currency":"RUB","date":"2026-01-01","amount":"5000"},
            "operation":"opening_balance"
        }]
    })
}

fn context() -> Value {
    json!({"from":"2026-01","as_of":"2026-01-31","known_at":"2026-01-31"})
}

fn execute(state: &Value, action: Value) -> Value {
    serde_json::from_str(&calculate(
        &json!({"version":1,"state":state,"action":action}).to_string(),
    ))
    .unwrap()
}

#[test]
fn native_transfer_operations_reject_live_categories() {
    let mut state = raw_state();
    state["accounts"] = json!(["included", {"id":"vault","off_budget":true}]);
    state["facts"] = json!([
        {"movement":{"id":"out","account":"included","currency":"RUB","date":"2026-01-02","amount":"-100"},
         "operation":{"transfer":{"credit":"in","category":"expense"}}},
        {"movement":{"id":"in","account":"vault","currency":"RUB","date":"2026-01-02","amount":"100"}}
    ]);
    let action = json!({"project":context()});
    assert_eq!(
        execute(&state, action.clone())["error"]["code"],
        "invalid_transfer_category"
    );
    state["facts"][0]["operation"]["transfer"]["category"] = Value::Null;
    assert_eq!(
        execute(&state, action.clone())["effects"]["budget"]["months"]["2026-01"]["available"],
        "-100"
    );
    state["facts"][0]["movement"]["account"] = json!("vault");
    state["facts"][1]["movement"]["account"] = json!("included");
    assert_eq!(
        execute(&state, action.clone())["effects"]["budget"]["months"]["2026-01"]["available"],
        "100"
    );
    state["facts"][0]["operation"]["transfer"]["category"] = json!("income");
    assert_eq!(
        execute(&state, action.clone())["error"]["code"],
        "invalid_transfer_category"
    );
    state["facts"][0]["operation"]["transfer"]["category"] = Value::Null;
    state["facts"][1]["operation"] = json!({"income":{"category":"income"}});
    assert_eq!(execute(&state, action)["error"]["code"], "invalid_transfer");
}

#[test]
fn legacy_account_ids_and_records_default_to_budget_inclusion() {
    let legacy = raw_state();
    let baseline = execute(&legacy, json!({"project":context()}));
    assert_eq!(baseline["effects"]["ledger"]["bank"], "5000");
    for account in [
        json!("included"),
        json!({"id":"included"}),
        json!({"id":"included","off_budget":false}),
        json!({"id":"included","offBudget":false}),
    ] {
        let mut state = legacy.clone();
        state["accounts"] = json!([account]);
        assert_eq!(execute(&state, json!({"project":context()})), baseline);
        let result = execute(
            &state,
            json!({"apply":{
                "context":context(),"commands":[{"add_account":"legacy-added"}]
            }}),
        );
        assert_eq!(
            result["state"]["accounts"],
            json!([
                {"id":"included","off_budget":false},
                {"id":"legacy-added","off_budget":false}
            ]),
            "{result}"
        );
        assert!(result["state"].get("tracking_accounts").is_none());
        assert_eq!(result["effects"]["budget"], baseline["effects"]["budget"]);
    }
}

#[test]
fn add_account_preserves_budget_exclusion_across_edits_and_reload() {
    let state = raw_state();
    let baseline = execute(&state, json!({"project":context()}));
    for flag in ["off_budget", "offBudget"] {
        let change = json!({"context":context(),"commands":[
            {"add_account":{"id":"excluded",flag:true}},
            {"opening":{"id":"excluded-opening","account":"excluded","amount":"10000","floor":"2026-01"}},
            {"insert":{
                "movement":{"id":"excluded-income","account":"excluded","currency":"RUB","date":"2026-01-02","amount":"1000"},
                "operation":{"income":{"category":"income"}}
            }}
        ]});
        let added = execute(&state, json!({"apply":change}));
        assert_eq!(added, execute(&state, json!({"preview":change})));
        assert_eq!(
            added["state"]["accounts"],
            json!([
                {"id":"excluded","off_budget":true},{"id":"included","off_budget":false}
            ]),
            "{added}"
        );
        assert!(added["state"].get("tracking_accounts").is_none());
        assert_eq!(
            added["effects"]["ledger"]["accounts"]["excluded"]["accepted"],
            "11000"
        );
        assert_eq!(added["effects"]["budget"], baseline["effects"]["budget"]);
        assert_eq!(
            added["effects"]["analytics"],
            baseline["effects"]["analytics"]
        );
        let reload = execute(&added["state"], json!({"project":context()}));
        assert_eq!(reload["effects"], added["effects"]);
        let mut filtered_context = context();
        filtered_context["account"] = json!("excluded");
        assert!(
            execute(&added["state"], json!({"project":filtered_context}))
                .get("error")
                .is_none()
        );
        let planned = execute(
            &added["state"],
            json!({"apply":{
                "context":context(),"commands":[{"assign":{"category":"expense","period":"2026-01","amount":"500"}}]
            }}),
        );
        assert_eq!(planned["state"]["accounts"], added["state"]["accounts"]);
        assert!(planned["state"].get("tracking_accounts").is_none());
        assert_eq!(
            execute(&planned["state"], json!({"project":context()}))["effects"],
            planned["effects"]
        );
        let reconciled = execute(
            &added["state"],
            json!({"apply":{
                "context":context(),"commands":[{"reconcile":{"id":"adjustment","account":"excluded","target":"12000"}}]
            }}),
        );
        assert_eq!(reconciled["state"]["accounts"], added["state"]["accounts"]);
        assert_eq!(
            reconciled["effects"]["ledger"]["accounts"]["excluded"]["accepted"],
            "12000"
        );
        assert_eq!(
            reconciled["effects"]["budget"],
            baseline["effects"]["budget"]
        );
        assert_eq!(
            execute(&reconciled["state"], json!({"project":context()}))["effects"],
            reconciled["effects"]
        );
        let removed = execute(
            &added["state"],
            json!({"apply":{
                "context":context(),"commands":[
                    {"delete":"excluded-opening"},{"delete":"excluded-income"},{"remove_account":"excluded"},
                    {"add_account":"excluded"}
                ]
            }}),
        );
        assert_eq!(
            removed["state"]["accounts"][0],
            json!({"id":"excluded","off_budget":false})
        );
    }
}

#[test]
fn account_records_validate_identity_and_reject_separate_tracking_state() {
    for account in [
        json!({"off_budget":true}),
        json!({"id":" "}),
        json!({"id":"included","off_budget":"true"}),
        json!({"id":"included","unknown":true}),
    ] {
        let mut state = raw_state();
        state["accounts"] = json!([account]);
        assert_eq!(
            execute(&state, json!("validate"))["error"]["code"],
            "invalid_request"
        );
    }
    let mut state = raw_state();
    state["accounts"] = json!(["included",{"id":"included","off_budget":true}]);
    assert_eq!(
        execute(&state, json!("validate"))["error"]["code"],
        "duplicate_account"
    );
    let mut state = raw_state();
    state["tracking_accounts"] = json!(["included"]);
    assert_eq!(
        execute(&state, json!("validate"))["error"]["code"],
        "invalid_request"
    );
}
