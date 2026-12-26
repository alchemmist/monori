use mfk::{Session, calculate};
use proptest::prelude::*;
use serde_json::{Value, json};
fn fixture(name: &str) -> Value {
    let cases: Vec<Value> = serde_json::from_str(include_str!("scenarios/snapshots.json")).unwrap();
    cases.into_iter().find(|c| c["id"] == name).unwrap()["facts"].take()
}
fn run(r: &Value) -> Value {
    serde_json::from_str(&calculate(&r.to_string())).unwrap()
}
fn num(v: &Value) -> i128 {
    v.as_str().unwrap().parse().unwrap()
}
fn journal(e: &Value) {
    let mut bank = 0;
    for post in e["journal"].as_array().unwrap() {
        let n = num(&post["bank"]);
        assert_eq!(n + num(&post["offset"]), 0);
        bank += n;
    }
    assert_eq!(bank, num(&e["ledger"]["bank"]));
}
#[test]
fn replay_and_verify() {
    let cases: Vec<Value> = serde_json::from_str(include_str!("scenarios/snapshots.json")).unwrap();
    for c in cases {
        let mut req = c["facts"].clone();
        let v = run(&req);
        for (k, want) in c["checks"].as_object().unwrap() {
            assert_eq!(v.pointer(k), Some(want), "{} {k}", c["id"]);
        }
        if v.get("effects").is_none() {
            assert!(v.get("state").is_none());
            continue;
        }
        let e = &v["effects"];
        journal(e);
        if let Some(change) = req["action"].get("preview").cloned() {
            req["action"] = json!({"apply":change});
            assert_eq!(run(&req), v);
            req["state"] = v["state"].clone();
            req["action"] = json!({"project":change["context"]});
            assert_eq!(run(&req)["effects"], *e);
        }
        let mut report = req.clone();
        report["action"] = json!({"analytics":req["action"]["project"]});
        assert_eq!(run(&report)["value"], e["analytics"], "{}", c["id"]);
        req["action"] = json!({"verify":{"context":req["action"]["project"],"witness":e}});
        assert_eq!(run(&req)["verified"], true);
        req["action"]["verify"]["witness"]["derivation"] = json!([]);
        assert_eq!(run(&req)["verified"], false);
    }
}
#[test]
fn immutable_failed_edits() {
    let req = fixture("SPLIT-002");
    let s = Session::load(&req["state"].to_string()).unwrap();
    let ctx = &req["action"]["preview"]["context"];
    let query = json!({"project":ctx}).to_string();
    let before = s.execute(&query);
    assert!(
        s.execute(&req["action"].to_string())
            .contains("missing_target")
    );
    assert_eq!(s.execute(&query), before);
    let action = json!({"apply":{"context":ctx,"commands":[{"delete":"purchase"},{"delete":"r"}]}});
    let after: Value = serde_json::from_str(&s.execute(&action.to_string())).unwrap();
    assert_eq!(after["effects"]["ledger"]["bank"], "0");
    assert_eq!(s.execute(&query), before);
}
#[test]
fn malformed_links() {
    for (pointer, value, code) in [
        ("/0/operation/expense/parts/1/id", "left", "duplicate_part"),
        (
            "/0/operation/expense/parts/1/category",
            "missing",
            "missing_category",
        ),
        ("/1/operation/refund/part", "lost", "missing_target"),
        ("/1/movement/date", "2025-12-01", "refund_before_purchase"),
        ("/1/movement/amount", "0", "invalid_credit"),
        ("/1/movement/amount", "-1", "invalid_credit"),
        ("/1/movement/account", "unknown", "missing_account"),
        ("/1/movement/amount", "+1", "invalid_minor_units"),
    ] {
        let mut r = fixture("SPLIT-002");
        *r["state"]["facts"].pointer_mut(pointer).unwrap() = json!(value);
        r["action"] = json!("validate");
        assert_eq!(run(&r)["error"]["code"], code);
    }
}
proptest! {
    #![proptest_config(ProptestConfig::with_cases(96))]
    #[test]
    fn transfer_conservation(n in 1..=i64::MAX, cutoff in any::<bool>()) {
        let mut r = fixture("TRANSFER-005");
        r["state"]["facts"].as_array_mut().unwrap().remove(0);
        r["state"]["facts"][0]["movement"]["amount"] = json!((-n).to_string());
        r["state"]["facts"][1]["movement"]["amount"] = json!(n.to_string());
        if cutoff {
            r["action"]["project"]["as_of"] = json!("2026-02-01");
        }
        let v = run(&r);
        let e = &v["effects"];
        journal(e);
        prop_assert_eq!(&e["ledger"]["with_clearing"], "0");
        prop_assert_eq!(
            &e["ledger"]["bank"],
            &json!(if cutoff { 0 } else { -n }.to_string())
        );
        prop_assert_eq!(&e["analytics"]["monthly"], &json!({}));
    }
    #[test]
    fn exact_parts(a in 1..(i64::MAX/3), b in 1..(i64::MAX/3), credit in 1..(i64::MAX/3)) {
        let mut r = fixture("FILTER-001");
        let f = &mut r["state"]["facts"];
        f[0]["movement"]["amount"] = json!((-(a + b)).to_string());
        f[0]["operation"]["expense"]["parts"][0]["amount"] = json!(a.to_string());
        f[0]["operation"]["expense"]["parts"][1]["amount"] = json!(b.to_string());
        f[1]["movement"]["amount"] = json!(credit.to_string());
        let v = run(&r);
        if credit > b {
            prop_assert_eq!(&v["error"]["code"], "refund_exceeds_purchase");
        } else {
            journal(&v["effects"]);
            prop_assert_eq!(
                num(&v["effects"]["analytics"]["monthly"]["2026-01"]["expense"]),
                i128::from(b - credit)
            );
            prop_assert_eq!(
                num(&v["effects"]["ledger"]["bank"]),
                i128::from(credit - a - b - 700)
            );
        }
        r["state"]["facts"][0]["operation"]["expense"]["parts"]
            .as_array_mut()
            .unwrap()
            .reverse();
        r["state"]["facts"].as_array_mut().unwrap().reverse();
        prop_assert_eq!(run(&r), v);
    }
    #[test]
    fn command_equivalence(amount in -1000000i64..1000000) {
        let mut req = fixture("EDIT-001");
        req["action"]["preview"]["commands"][0]["assign"]["amount"] = json!(amount.to_string());
        let a = run(&req);
        req["action"] = json!({"apply":req["action"]["preview"]});
        let b = run(&req);
        prop_assert_eq!(a, b);
    }
}

#[test]
fn available_witness() {
    let req = fixture("SPLIT-001");
    let v = run(&req);
    let e = &v["effects"];
    let mut carried = 0;
    let mut late = std::collections::BTreeMap::new();
    for step in e["derivation"].as_array().unwrap() {
        let period = step["period"].as_str().unwrap();
        match step["rule"].as_str().unwrap() {
            "R2" => {
                let source = req["state"]["facts"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .find(|f| f["movement"]["id"] == step["fact"])
                    .unwrap();
                assert_eq!(source["operation"]["refund"]["part"], step["part"]);
                assert_eq!(source["movement"]["amount"], step["amount"]);
                *late.entry(period).or_insert(0i128) += num(&step["amount"]);
            }
            "B2" => assert_eq!(
                num(&step["carry"]) + num(&step["assigned"]) + num(&step["outflow"]),
                num(&step["balance"])
            ),
            "B1" => {
                let samples = e["budget"]["months"][period].as_object().unwrap();
                assert_eq!(num(&step["previous"]), carried);
                assert_eq!(num(&step["late"]), late.remove(period).unwrap_or_default());
                carried += num(&step["income"])
                    + num(&step["opening"])
                    + num(&step["debt"])
                    + num(&step["late"])
                    - num(&step["assigned"]);
                assert_eq!(num(&samples["available"]), carried);
            }
            "L1" | "A1" | "R1" => (),
            other => panic!("unexpected rule: {other}"),
        }
    }
    assert!(late.is_empty());
    assert_eq!(carried, 192500);
}

#[test]
fn session_isolation() {
    let mut r = fixture("EDIT-001");
    let session = Session::load(&r["state"].to_string()).unwrap();
    for account in ["a", "b", "a"] {
        let change = &mut r["action"]["preview"];
        change["context"]["explain"] = json!(false);
        change["context"]["journal"] = json!(false);
        change["context"]["account"] = json!(account);
        change["compact"] = json!(true);
        let result: Value =
            serde_json::from_str(&session.execute(&r["action"].to_string())).unwrap();
        assert!(result.get("state").is_none());
        let mut expected = r.clone();
        expected["state"]["assignments"] = result["assignments"].clone();
        expected["action"] = json!({"project":r["action"]["preview"]["context"]});
        assert_eq!(result["effects"], run(&expected)["effects"]);
    }
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(48))]
    #[test]
    fn schedule_conservation(target in 1001..i64::MAX, months in 1u8..=120) {
        let mut r=fixture("DISTRIBUTE-001");
        r["state"]["categories"][3]["goal"]=json!(target.to_string());
        r["action"]["preview"]["commands"][0]["distribute"]["months"]=json!(months);
        let result=run(&r);
        let plan=result["state"]["assignments"].as_array().unwrap();
        prop_assert_eq!(plan.len(),usize::from(months)+1);
        let amounts=plan.iter().map(|a|num(&a["amount"])).collect::<Vec<_>>();
        prop_assert_eq!(amounts.iter().sum::<i128>(),i128::from(target));
        prop_assert!(amounts[1..].windows(2).all(|pair|pair[0]>=pair[1]));
        prop_assert!(amounts[1]-amounts[usize::from(months)]<=1);
    }
}

#[test]
fn legacy_date_scope() {
    let input = json!({"category":"c","purchase":{"id":"p","date":"0000-01-01","currency":"RUB","amount":"-1","account":"a"},"refunds":[]});
    assert_eq!(run(&input)["effects"]["gross"], "1");
    let mut r = fixture("CLASSIFY-001");
    r["state"]["facts"][0]["movement"]["date"] = json!("0000-01-01");
    assert_eq!(run(&r)["error"]["code"], "invalid_date");
}
#[test]
fn repair_requires_no_baseline_except_reconciliation() {
    let mut r = fixture("REPAIR-001");
    r["action"]["preview"]["commands"] =
        json!([{"reconcile":{"id":"a1","target":"12","account":"a"}}]);
    assert_eq!(run(&r)["error"]["code"], "unavailable_target");
}
#[test]
fn historical_gaps_charge_debt_once() {
    let mut r = fixture("YEAR-001");
    r["state"]["facts"][0]["movement"]["date"] = json!("1999-12-31");
    let dense = run(&r);
    r["action"]["project"]["explain"] = json!(false);
    let sparse = run(&r);
    assert_eq!(dense["effects"]["budget"], sparse["effects"]["budget"]);
    assert_eq!(
        sparse["effects"]["budget"]["months"]["2026-01"]["available"],
        "-5000"
    );
}
#[test]
fn lifetime_assignments_are_not_a_goal_balance() {
    let mut r = fixture("FILTER-001");
    r["state"]["facts"] = json!([]);
    let mut facts = vec![];
    for (id, date, n, op) in [
        (
            "salary",
            "2025-12-01",
            i64::MAX,
            json!({"income":{"category":"cashback"}}),
        ),
        (
            "spent",
            "2025-12-02",
            -i64::MAX,
            json!({"expense":{"category":"food"}}),
        ),
        (
            "new",
            "2026-01-01",
            1,
            json!({"income":{"category":"cashback"}}),
        ),
    ] {
        facts.push(json!({"movement":{"id":id,"account":"a","currency":"RUB","date":date,"amount":n.to_string()},"operation":op}));
    }
    r["state"]["facts"] = json!(facts);
    r["state"]["assignments"] = json!([{"category":"food","period":"2025-12","amount":i64::MAX.to_string()},{"category":"food","period":"2026-01","amount":"1"}]);
    let v = run(&r);
    assert_eq!(
        v["effects"]["budget"]["months"]["2026-01"]["categories"]["food"]["balance"],
        "1"
    );
}

#[test]
fn mixed_commands_are_atomic() {
    let mut r = fixture("RECONCILE-001");
    let commands = &mut r["action"]["preview"]["commands"];
    commands
        .as_array_mut()
        .unwrap()
        .insert(0, json!({"delete":"missing"}));
    assert_eq!(run(&r)["error"]["code"], "reconcile_alone");
    let mut mixed = fixture("CLASSIFY-001");
    mixed["action"]["preview"]["commands"]
        .as_array_mut()
        .unwrap()
        .push(json!({"assign":{"category":"food","period":"2025-11","amount":"4000"}}));
    let output = run(&mixed);
    assert_eq!(output["state"]["assignments"][0]["amount"], "4000");
    assert_eq!(
        output["effects"]["budget"]["months"]["2026-01"]["categories"]["food"]["balance"],
        "1000"
    );
}
#[test]
fn disjoint_contracts_and_signed_openings() {
    let mut r = fixture("RECONCILE-001");
    r["action"] = json!("validate");
    r["state"]["facts"][0]["movement"]["amount"] = json!(i64::MIN.to_string());
    assert_eq!(run(&r)["error"]["code"], "overflow");
    r["state"]["facts"][0]["movement"]["amount"] = json!("-1");
    assert_eq!(run(&r)["valid"], true);
    r["purchase"] = r["state"]["facts"][0]["movement"].clone();
    r["refunds"] = json!([]);
    r["category"] = json!("food");
    assert_eq!(run(&r)["error"]["code"], "invalid_request");
}

#[test]
fn exact_refund_identity_and_session_shape() {
    let mut r = fixture("SPLIT-005");
    let simple = json!({"expense":{"category":"food"}});
    let split = r["state"]["facts"][0]["operation"].clone();
    r["state"]["facts"][0]["operation"] = simple;
    assert_eq!(run(&r)["error"]["code"], "missing_target");
    r["state"]["facts"][1]["operation"]["refund"]["part"] = Value::Null;
    assert_eq!(run(&r)["effects"]["ledger"]["bank"], "-4000");
    r["state"]["facts"][0]["operation"] = split;
    assert_eq!(run(&r)["error"]["code"], "missing_target");
    let legacy =
        json!({"category":"food","purchase":r["state"]["facts"][0]["movement"],"refunds":[]});
    assert!(Session::load(&legacy.to_string()).is_err());
}
#[test]
fn planning_activity_matches_full_reload() {
    let mut request = fixture("EDIT-001");
    request["action"]["preview"]["context"]["activity"] = json!(true);
    let result = run(&request);
    request["state"] = result["state"].clone();
    request["action"] = json!({"project":request["action"]["preview"]["context"]});
    assert!(result["effects"]["activity"].is_array());
    assert_eq!(result["effects"], run(&request)["effects"]);
}

#[test]
fn diff_preserves_present_nulls() {
    let mut r = fixture("EDIT-001");
    r["action"]["preview"]["commands"] = json!([
        {"set_category":{"id":"holiday","group":"z","goal":"6000","deadline":"2026-12-01"}},
        {"set_category":{"id":"food","group":"x","goal":"1500"}},
    ]);
    let output = run(&r);
    let changes = output["diff"].as_array().unwrap();
    let goal = json!(["budget", "months", "2026-01", "categories", "food", "goal"]);
    let deadline = json!([
        "budget",
        "months",
        "2026-01",
        "categories",
        "holiday",
        "goal",
        "deadline"
    ]);
    let added = changes.iter().find(|c| c["path"] == goal).unwrap();
    assert_eq!(added["kind"], "add");
    assert_eq!(added["before"], Value::Null);
    let replaced = changes.iter().find(|c| c["path"] == deadline).unwrap();
    assert_eq!(replaced["kind"], "replace");
    assert_eq!(replaced["before"], Value::Null);
    r["state"] = output["state"].clone();
    r["action"]["preview"]["commands"] = json!([{"set_category":{"id":"food","group":"x"}}]);
    let output = run(&r);
    let removed = output["diff"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["path"] == goal)
        .unwrap();
    assert_eq!(removed["kind"], "remove");
    assert_eq!(removed["after"], Value::Null);
}

#[test]
fn monori_reconciliation_counts_split_parents_once_and_checks_delta() {
    let mut request = json!({"balances":{"snapshot":{"accounts":[{"id":1,"openingBalance":100}],"transactions":[
        {"accountId":1,"amount":-40,"hasParts":true},
        {"accountId":1,"amount":50},
        {"accountId":1,"amount":-20,"categoryId":3,"hidden":true},
        {"accountId":1,"amount":-5,"source":"adjustment","hidden":true}
    ]},"actual":{"1":75}}});
    assert_eq!(
        run(&request)["value"]["1"],
        json!({"accepted":"55","delta":"20"})
    );
    request["balances"]["actual"]["1"] = json!(i64::MIN);
    assert_eq!(run(&request)["error"]["code"], "overflow");
}

#[test]
fn dashboard_tracks_economic_days_and_leap_month_forecast() {
    let input = json!({"floor":"2024-01","snapshot":{"accounts":[{"id":1}],"groups":[{"id":1,"kind":"expense"}],"categories":[{"id":1,"groupId":1}],"transactions":[
        {"id":1,"accountId":1,"amount":-500,"date":"2024-02-01","categoryId":1},
        {"id":2,"accountId":1,"amount":100,"date":"2024-03-01","refundOfId":1}
    ]}});
    let session = Session::load(&input.to_string()).unwrap();
    let mut request = json!({"dashboard":{"today":"2024-02-10","cumulative":["2024-02-01","2024-02-02"],"stack":["2024-02"]}});
    let response: Value = serde_json::from_str(&session.execute(&request.to_string())).unwrap();
    let v = &response["value"];
    assert_eq!(v["forecast"], json!(["11600", "10"]));
    assert_eq!(v["cumulative"]["2024-02-02"], "-400");
    assert_eq!(v["groups"]["2024-02"]["1"], "400");
    request["dashboard"]["cumulative"] = json!(["2024-02", "2024-02"]);
    let rejected: Value = serde_json::from_str(&session.execute(&request.to_string())).unwrap();
    assert_eq!(rejected["error"]["code"], "invalid_range");
}

#[test]
fn reservations_keep_metadata_totals_separate_from_import_proposals() {
    let output = run(
        &json!({"reserve":{"purchases":[[1,-100,[80]],[2,-50,[]],[3,-100,[0]]],"requests":[[15,[1,2]],[15,[1,2]],[35,[2]],[1,[2,3]],[5,[1]]]}}),
    );
    assert_eq!(output["value"]["totals"], json!({"1":"80","2":"0","3":"0"}));
    assert_eq!(output["value"]["targets"], json!([1, 2, 2, null, 1]));
}

#[test]
fn split_dividers_preserve_the_total_and_nonempty_neighbors() {
    for (edit, parts, stops) in [
        (
            json!({"shift":i64::MIN}),
            json!(["1", "30", "69"]),
            json!(["1", "31", "100"]),
        ),
        (
            json!({"boundary":[1,i64::MAX]}),
            json!(["20", "79", "1"]),
            json!(["20", "99", "100"]),
        ),
        (
            json!({"boundary":[0,32]}),
            json!(["32", "18", "50"]),
            json!(["32", "50", "100"]),
        ),
    ] {
        let mut request = edit;
        request["parts"] = json!([20, 30, 50]);
        let output = run(&json!({"allocation":request}));
        assert_eq!(output["value"]["parts"], parts);
        assert_eq!(output["value"]["stops"], stops);
    }
    for parts in [json!([0, 5]), json!([5]), json!([i64::MAX, 1])] {
        assert!(run(&json!({"allocation":{"parts":parts}}))["error"].is_object());
    }
}

#[test]
fn exact_bank_decimals_never_round_or_truncate() {
    for (raw, expected) in [
        ("-92233720368547758.08", "-9223372036854775808"),
        ("+00001.2", "120"),
        ("-0", "0"),
        ("3", "300"),
    ] {
        assert_eq!(run(&json!({"decimal":raw}))["value"], expected);
    }
    for raw in ["92233720368547758.08", "1.005", "1e2", "--1", "1.", "", "."] {
        assert!(run(&json!({"decimal":raw}))["error"].is_object());
    }
}

#[test]
fn partial_monori_history_has_no_balances_or_reports() {
    let snapshot =
        json!({"accounts":[{"id":1,"openingBalance":100}],"transactions":[],"transactionsTotal":1});
    for request in [
        json!({"balances":{"snapshot":snapshot}}),
        json!({"workbook":snapshot}),
        json!({"openings":{"snapshot":snapshot,"floor":"2026-01"}}),
        json!({"activity":snapshot}),
    ] {
        let output = run(&request);
        assert_eq!(output["error"]["code"], "incomplete_snapshot");
        assert!(output.get("value").is_none());
    }
    let input = json!({"snapshot":snapshot,"floor":"2026-01"});
    let error = Session::load(&input.to_string()).err().unwrap();
    assert!(error.contains("incomplete_snapshot"));
}

#[test]
fn manual_bank_links_keep_the_unexplained_difference_in_clearing() {
    for credit in [90, 110] {
        let mut input = json!({"floor":"2026-01","snapshot":{"accounts":[{"id":1},{"id":2}],
            "transactions":[{"id":1,"accountId":1,"date":"2026-01-31","amount":-100,"source":"sync"},
            {"id":2,"accountId":2,"date":"2026-02-01","amount":credit,"source":"manual"}],
            "transfers":[{"outTxId":1,"inTxId":2,"origin":"manual"}]}});
        let session = Session::load(&input.to_string()).unwrap();
        for (date, bank) in [("2026-01-31", -100), ("2026-02-28", credit - 100)] {
            let action = json!({"project":{"from":"2026-01","as_of":date,"known_at":"2026-02-28"}});
            let result: Value =
                serde_json::from_str(&session.execute(&action.to_string())).unwrap();
            let effects = &result["effects"];
            assert_eq!(effects["ledger"]["bank"], bank.to_string(), "{result}");
            assert_eq!(effects["ledger"]["clearing"], (-bank).to_string());
            assert_eq!(effects["ledger"]["with_clearing"], "0");
            assert_eq!(effects["analytics"]["monthly"], json!({}));
            assert_eq!(effects["budget"]["months"]["2026-01"]["available"], "0");
        }
        for (origin, source) in [("auto", "sync"), ("manual", "transfer")] {
            input["snapshot"]["transfers"][0]["origin"] = json!(origin);
            input["snapshot"]["transactions"][0]["source"] = json!(source);
            assert!(
                Session::load(&input.to_string())
                    .err()
                    .unwrap()
                    .contains("transfer_mismatch")
            );
        }
    }
}

#[test]
fn manual_permission_cannot_leak_to_another_transfer() {
    let mut input = json!({"floor":"2026-01","snapshot":{"accounts":[{"id":1},{"id":2}],
        "transactions":[{"id":3,"accountId":1,"date":"2026-01-02","amount":-100},
        {"id":2,"accountId":2,"date":"2026-01-02","amount":99},
        {"id":1,"accountId":2,"date":"2026-01-02","amount":98}],
        "transfers":[{"outTxId":3,"inTxId":1,"origin":"manual"},{"outTxId":3,"inTxId":2,"origin":"auto"}]}});
    for _ in 0..2 {
        assert!(
            Session::load(&input.to_string())
                .err()
                .unwrap()
                .contains("duplicate_transfer")
        );
        input["snapshot"]["transfers"]
            .as_array_mut()
            .unwrap()
            .reverse();
    }
    input["snapshot"]["transfers"] = json!([{"outTxId":1,"inTxId":3,"origin":"manual"}]);
    assert!(
        Session::load(&input.to_string())
            .err()
            .unwrap()
            .contains("invalid_transfer")
    );
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(96))]
    #[test]
    fn manual_transfer_clearing_tracks_either_residual_sign(
        debit in 1..=i64::MAX, credit in 1..=i64::MAX, reverse in any::<bool>()
    ) {
        let mut rows=json!([{"id":42,"accountId":1,"date":"2026-01-01","amount":-debit},
            {"id":7,"accountId":2,"date":"2026-01-01","amount":credit}]);
        if reverse {rows.as_array_mut().unwrap().reverse();}
        let input=json!({"floor":"2026-01","snapshot":{"accounts":[{"id":1},{"id":2}],
            "transactions":rows,"transfers":[{"outTxId":42,"inTxId":7,"origin":"manual"}]}});
        let session=Session::load(&input.to_string()).unwrap();
        let action=json!({"project":{"from":"2026-01","as_of":"2026-01-01","known_at":"2026-01-01","journal":true}});
        let result:Value=serde_json::from_str(&session.execute(&action.to_string())).unwrap();
        let e=&result["effects"];
        journal(e);
        prop_assert_eq!(num(&e["ledger"]["bank"]),i128::from(credit-debit));
        prop_assert_eq!(num(&e["ledger"]["clearing"]),i128::from(debit-credit));
        prop_assert_eq!(num(&e["ledger"]["accounts"]["1"]["accepted"]),-i128::from(debit));
        prop_assert_eq!(num(&e["ledger"]["accounts"]["2"]["accepted"]),i128::from(credit));
    }
}

#[test]
fn later_reimbursement_restates_consumption_but_never_funds_earlier_months() {
    for assigned in ["1000", "3000"] {
        let mut req = fixture("SPLIT-001");
        req["state"]["assignments"][1]["amount"] = json!(assigned);
        req["state"]["facts"][2]["movement"]["date"] = json!("2026-07-01");
        req["action"]["project"]["as_of"] = json!("2026-07-01");
        let before = run(&req);
        req["action"]["project"]["known_at"] = json!("2026-07-01");
        let after = run(&req);
        let old = &before["effects"]["budget"]["months"];
        let new = &after["effects"]["budget"]["months"];
        assert_eq!(old["2026-01"]["categories"]["home"]["outflow"], "-2000");
        let jan = &new["2026-01"]["categories"]["home"];
        assert_eq!(jan["outflow"], "-1000");
        assert_eq!(num(&jan["balance"]), num(&jan["cash_balance"]) + 1000);
        assert_eq!(new["2026-01"]["overspent"], "0");
        for m in 1..=7 {
            let key = format!("2026-{m:02}");
            assert_eq!(
                num(&new[&key]["available"]) - num(&old[&key]["available"]),
                if m == 7 { 1000 } else { 0 }
            );
            assert_eq!(
                new[&key]["categories"]["home"]["cash_balance"],
                old[&key]["categories"]["home"]["balance"]
            );
            if m > 1 {
                assert_eq!(new[&key]["categories"], old[&key]["categories"]);
            }
        }
    }
}

#[test]
fn packed_grid_preserves_exact_minor_units_and_rejects_invalid_edits() {
    let mut r = fixture("GRID-001");
    let session = Session::load(&r["state"].to_string()).unwrap();
    let request = r["action"].to_string();
    let table = session.budget_table(&request).unwrap();
    assert_eq!(&table[..7], &[1, 2, 2, 10, 20, 1, 2]);
    assert_eq!(table.len(), 7 + 2 * 20);
    assert_eq!(&table[7..11], &[500, 0, 500, 0]);
    assert_eq!(&table[27..31], &[0, 0, 500, 0]);
    assert_eq!(&table[41..], &[0, 0, -1500, 0, 0, 0]);
    let budgets = &mut r["action"]["budget_grid"]["budgets"];
    budgets[0]["amount"] = json!(i64::MAX);
    let invalid = r["action"].to_string();
    let error = session.budget_table(&invalid).unwrap_err();
    assert!(error.contains("overflow"));
    assert_eq!(error, session.execute(&invalid));
    r["action"]["budget_grid"]["budgets"][1]["amount"] = json!(0);
    let exact = session.budget_table(&r["action"].to_string()).unwrap();
    assert_eq!(exact[7], i64::MAX);
    assert_eq!(exact[23], -i64::MAX);
    assert!(
        session
            .budget_table("\"validate\"")
            .unwrap_err()
            .contains("invalid_request")
    );
    assert_eq!(session.budget_table(&request).unwrap(), table);
}

#[test]
fn portable_basis_replays_late_refunds_and_rejects_malformed_input() {
    let snapshot = json!({"accounts":[{"id":1,"openingBalance":100000}],"groups":[{"id":1,"kind":"expense"}],"categories":[{"id":1,"groupId":1}],"transactions":[{"id":1,"accountId":1,"categoryId":1,"amount":-50000,"date":"2026-01-08","description":"secret"},{"id":2,"accountId":1,"categoryId":1,"amount":47000,"date":"2026-02-01","refundOfId":1}],"budgets":[{"year":2026,"month":1,"categoryId":1,"amount":3000}]});
    let raw = mfk::BudgetBasis::export(snapshot.to_string().as_bytes(), "2026-01").unwrap();
    assert!(!raw.windows(6).any(|w| w == b"secret"));
    for i in 0..raw.len() {
        assert!(mfk::BudgetBasis::load(&raw[..i]).is_err());
    }
    let mut corrupt = raw.clone();
    corrupt[5] += 1;
    assert!(mfk::BudgetBasis::load(&corrupt).is_err());
    corrupt = raw.clone();
    corrupt.push(1);
    assert!(mfk::BudgetBasis::load(&corrupt).is_err());
    let basis = mfk::BudgetBasis::load(&raw).unwrap();
    let full = Session::load(&json!({"snapshot":snapshot,"floor":"2026-01"}).to_string()).unwrap();
    for amount in [3000, 60000, 0, 3000] {
        let action = json!({"budget_grid":{"context":{"from":"2026-01","through":"2026-03","known_at":"9999-12-31","as_of":"9999-12-31"},"budgets":[{"year":2026,"month":1,"categoryId":1,"amount":amount}]}});
        let edits = if amount == 3000 {
            vec![]
        } else {
            vec![1, 2026, 1, amount]
        };
        assert_eq!(
            basis.table("2026-03", &edits).unwrap(),
            full.budget_table(&action.to_string()).unwrap()
        );
    }
    assert!(basis.table("2025-12", &[]).is_err());
    assert!(basis.table("2026-03", &[1]).is_err());
    assert!(basis.table("2026-03", &[1, 2026, 13, 1]).is_err());
    assert!(basis.table("2026-03", &[2, 2026, 1, 1]).is_err());
}

#[test]
fn ledger_delta_preserves_order_identity_and_exact_amounts() {
    use mfk::ledger::{Page, Row};
    let page = |ids: &[i64]| {
        Page {
            total: ids.len() as u32,
            rows: ids
                .iter()
                .map(|&id| {
                    serde_json::from_value::<Row>(json!({
                        "id":id,"date":"2026-03-01","amount":-id,"description":"Чай", "comment":"",
                        "mcc":"","source":"sync","hidden":false,"bankCategory":"Food","accountId":1,
                        "refundIds":[],"refundAmounts":{},"splits":[]
                    }))
                    .unwrap()
                })
                .collect(),
        }
        .encode()
        .unwrap()
    };
    let before = page(&[6, 5, 4, 3, 2, 1]);
    let ends = Page::record_layout(&before).unwrap();
    assert_eq!(ends.len(), 7);
    assert_eq!(ends[1].0, 6);
    let records = &before[ends[1].1 as usize..ends[3].1 as usize];
    let mut ledger = mfk::ledger::Ledger::default();
    ledger
        .append(Page::from_records(records, 2).unwrap())
        .unwrap();
    assert_eq!(ledger.physical_positions(&[4, 0, 5, 0]).unwrap(), [1, 0]);
    assert!(Page::from_records(records, 1).is_err());
    assert!(Page::from_records(records, 5001).is_err());
    assert!(Page::record_layout(&page(&[0])).is_err());
    for (id, pair) in (1..=6).rev().zip(ends.windows(2)) {
        assert_eq!(
            &before[pair[0].1 as usize..pair[1].1 as usize],
            &page(&[id])[7..]
        );
    }
    assert_eq!(Page::record_layout(&page(&[])).unwrap(), [(0, 7)]);
    assert!(Page::record_layout(&before[..before.len() - 1]).is_err());
    assert!(Page::record_layout(&[before.as_slice(), &[0]].concat()).is_err());
    assert!(Page::record_layout(b"MFKL\x02\x00\x89\x27").is_err());
    for after in [
        page(&[7, 6, 5, 4, 2, 1]),
        page(&[2, 1, 6, 5]),
        page(&[]),
        page(&[i64::MAX]),
    ] {
        let patch = Page::delta(&before, &after).unwrap();
        assert_eq!(Page::apply(&before, &patch).unwrap(), after);
        assert!(Page::apply(&before, &patch[..patch.len() - 1]).is_err());
        assert!(Page::apply(&before, &[patch.as_slice(), &[0]].concat()).is_err());
    }
    let unchanged = Page::delta(&before, &before).unwrap();
    assert!(Page::apply(&page(&[1]), &unchanged).is_err());
    assert!(Page::apply(&before, &before).is_err());
}

#[test]
fn mixed_currency_snapshots_and_binary_pages_project_the_same_valuations() {
    use mfk::{
        BudgetBasis,
        ledger::{Ledger, Page},
    };
    let mut snapshot = json!({
        "baseCurrency":"EUR", "transactionsTotal":1,
        "accounts":[{"id":1,"currency":"USD","openingBalance":20,"openingBaseAmount":15},
                    {"id":2,"currency":"GBP"}],
        "groups":[{"id":1,"kind":"expense"}],
        "categories":[{"id":1,"groupId":1},{"id":2,"groupId":1}],
        "transactions":[{"id":1,"accountId":1,"date":"2026-01-10","currency":"GBP",
            "amount":-2,"baseAmount":-3,"accountAmount":-4,"description":"Meal", "comment":"",
            "mcc":"","source":"sync","hidden":false,"bankCategory":"Food","refundIds":[],"refundAmounts":{},
            "splits":[{"id":1,"categoryId":1,"amount":-1,"comment":""},
                      {"id":2,"categoryId":2,"amount":-1,"comment":""}]}]
    });
    let input = |s: &Value| json!({"floor":"2026-01","snapshot":s}).to_string();
    let session = Session::load(&input(&snapshot)).unwrap();
    let context =
        json!({"from":"2026-01","as_of":"2026-01-31","known_at":"2026-01-31","journal":true});
    let action = json!({"project":context}).to_string();
    let result: Value = serde_json::from_str(&session.execute(&action)).unwrap();
    let effects = &result["effects"];
    assert_eq!(effects["currency"], "EUR");
    assert_eq!(
        effects["ledger"]["accounts"]["1"],
        json!({"observed":"16","accepted":"16"})
    );
    assert_eq!(effects["ledger"]["bank"], "12");
    journal(effects);
    assert_eq!(effects["analytics"]["totals"]["expense"], "3");
    let month = &effects["budget"]["months"]["2026-01"];
    assert_eq!(month["opening"], "15");
    assert_eq!(month["categories"]["1"]["spent"], "2");
    assert_eq!(month["categories"]["2"]["spent"], "1");
    assert_eq!(
        run(&json!({"activity":snapshot}))["value"],
        json!({"2026-1-1":"-2","2026-1-2":"-1"})
    );
    assert_eq!(
        run(&json!({"workbook":snapshot}))["value"]["totals"]["2026"],
        json!({"1":"-2","2":"-1"})
    );
    assert_eq!(
        run(&json!({"openings":{"snapshot":snapshot,"floor":"2026-01"}}))["value"]["2026-1"],
        "15"
    );
    let basis = BudgetBasis::export(snapshot.to_string().as_bytes(), "2026-01").unwrap();
    let grid = json!({"budget_grid":{"context":context,"budgets":[]}});
    assert_eq!(
        BudgetBasis::load(&basis)
            .unwrap()
            .table("2026-01", &[])
            .unwrap(),
        session.budget_table(&grid.to_string()).unwrap()
    );

    let mut page = Page {
        total: 1,
        rows: serde_json::from_value(snapshot["transactions"].take()).unwrap(),
    };
    snapshot.as_object_mut().unwrap().remove("transactions");
    let bytes = page.encode().unwrap();
    assert!(bytes.starts_with(b"MFKL\x02"));
    assert!(Page::load(b"MFKL\x01\x00\x00").is_err());
    let mut ledger = Ledger::default();
    ledger.append(Page::load(&bytes).unwrap()).unwrap();
    let row = ledger.lookup(1).unwrap();
    assert_eq!(
        (row.amount, row.base_amount, row.account_amount),
        (-2, Some(-3), Some(-4))
    );
    let query =
        serde_json::from_value(json!({"filter":{},"range":[-2,-2],"transfers":true,"expanded":[]}))
            .unwrap();
    let table = serde_json::to_value(ledger.table(query)).unwrap();
    assert_eq!(table["amount"], "-3");
    assert_eq!(table["amountBounds"], json!([-2, -2]));
    assert_eq!(
        serde_json::to_value(ledger.selection(&[1]).unwrap()).unwrap()["amount"],
        "-3"
    );
    assert_eq!(
        ledger.session(&input(&snapshot)).unwrap().execute(&action),
        session.execute(&action)
    );
    assert_eq!(ledger.budget_basis(&input(&snapshot)).unwrap(), basis);
    let balances = json!({"balances":{"snapshot":snapshot,"actual":{"1":17}}});
    let values: Value =
        serde_json::from_str(&ledger.balances(&balances.to_string()).unwrap()).unwrap();
    assert_eq!(values["1"], json!({"accepted":"16","delta":"1"}));
    page.rows[0].base_amount = Some(-5);
    let target = page.encode().unwrap();
    let delta = Page::delta(&bytes, &target).unwrap();
    assert!(delta.starts_with(b"MFKD\x02"));
    assert_eq!(Page::apply(&bytes, &delta).unwrap(), target);
}

#[test]
fn converted_parts_preserve_zero_shares_and_native_refund_limits() {
    let mut input = json!({"floor":"2026-01","snapshot":{
        "baseCurrency":"USD", "accounts":[{"id":1,"currency":"EUR"}],
        "groups":[{"id":1,"kind":"expense"}],
        "categories":[{"id":1,"groupId":1},{"id":2,"groupId":1}],
        "transactions":[{"id":1,"accountId":1,"date":"2026-01-10","amount":-4,"baseAmount":-1,
            "splits":[{"id":1,"categoryId":1,"amount":-2},{"id":2,"categoryId":2,"amount":-2}]},
            {"id":2,"accountId":1,"date":"2026-02-01","amount":2,"baseAmount":2,"refundOfId":1,"refundPartId":"1"}]
    }});
    let session = Session::load(&input.to_string()).unwrap();
    let action = json!({"project":{"from":"2026-01","as_of":"2026-02-28","known_at":"2026-02-28","activity":true}});
    let result: Value = serde_json::from_str(&session.execute(&action.to_string())).unwrap();
    let row = &result["effects"]["activity"][0];
    assert_eq!(row["gross"], "0");
    assert_eq!(row["refunded"], "2");
    assert_eq!(row["net"], "-2");
    assert_eq!(row["refundable"], "0");
    assert_eq!(result["effects"]["activity"][1]["gross"], "1");
    assert_eq!(
        result["effects"]["budget"]["months"]["2026-02"]["refunds"],
        "2"
    );
    input["snapshot"]["transactions"][1]["amount"] = json!(3);
    assert!(
        Session::load(&input.to_string())
            .err()
            .unwrap()
            .contains("refund_exceeds_purchase")
    );
    input["snapshot"]["transactions"][0]["splits"][0]["amount"] = json!(-1);
    assert!(
        Session::load(&input.to_string())
            .err()
            .unwrap()
            .contains("split_mismatch")
    );
}

#[test]
fn generated_fx_transfer_posts_each_valuation_without_inventing_spending() {
    let input = json!({"floor":"2026-01","snapshot":{
        "baseCurrency":"USD","accounts":[{"id":1,"currency":"EUR"},{"id":2,"currency":"GBP"}],
        "transactions":[{"id":1,"accountId":1,"date":"2026-01-01","amount":-100,"baseAmount":-110,"source":"transfer"},
                        {"id":2,"accountId":2,"date":"2026-01-01","amount":85,"baseAmount":108,"source":"transfer"}],
        "transfers":[{"outTxId":1,"inTxId":2,"origin":"manual"}]
    }});
    let session = Session::load(&input.to_string()).unwrap();
    let action = json!({"project":{"from":"2026-01","as_of":"2026-01-31","known_at":"2026-01-31"}});
    let result: Value = serde_json::from_str(&session.execute(&action.to_string())).unwrap();
    let effects = &result["effects"];
    assert_eq!(effects["ledger"]["accounts"]["1"]["accepted"], "-100");
    assert_eq!(effects["ledger"]["accounts"]["2"]["accepted"], "85");
    assert_eq!(effects["ledger"]["bank"], "-2");
    assert_eq!(effects["ledger"]["clearing"], "2");
    assert_eq!(effects["analytics"]["monthly"], json!({}));
}

#[test]
fn workbook_allocates_converted_parts_in_snapshot_order_not_uid_order() {
    for (base, expected) in [(10, vec![3, 4, 3]), (4, vec![1, 0, 1, 1, 0, 1])] {
        let count = expected.len();
        let categories: Vec<_> = (0..count).map(|id| json!({"id":id,"groupId":1})).collect();
        let parts: Vec<_> = (0..count).map(|id| json!({"id":id,"uid":format!("part-{}",(id+1)%count),"categoryId":id,"amount":-1})).collect();
        let snapshot = json!({"baseCurrency":"RUB","accounts":[{"id":1,"currency":"USD"}],
            "groups":[{"id":1,"kind":"expense"}],"categories":categories,
            "transactions":[{"id":1,"accountId":1,"date":"2026-01-05","amount":-(count as i64),"baseAmount":-base,"splits":parts}]});
        let workbook = run(&json!({"workbook":snapshot}));
        let activity = run(&json!({"activity":snapshot}));
        for (index, amount) in expected.into_iter().enumerate() {
            assert_eq!(
                workbook["value"]["totals"]["2026"][index.to_string()],
                (-amount).to_string()
            );
            assert_eq!(
                activity["value"][format!("2026-1-{index}")],
                (-amount).to_string()
            );
        }
    }
}
