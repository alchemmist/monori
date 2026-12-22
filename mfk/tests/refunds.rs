use mfk::calculate;
use proptest::prelude::*;
use serde_json::{Value, json};

fn movement(id: &str, date: &str, amount: i64) -> Value {
    json!({"id":id,"account":"a","currency":"RUB","date":date,"amount":amount.to_string()})
}

fn project(gross: i64, refunds: Vec<Value>) -> Value {
    let input =
        json!({"purchase":movement("p","2026-01-31",-gross),"category":"food","refunds":refunds});
    serde_json::from_str(&calculate(&input.to_string())).unwrap()
}

#[test]
fn largest_representable_gross() {
    assert_eq!(
        project(i64::MAX, vec![])["effects"]["gross"],
        i64::MAX.to_string()
    );
}

proptest! {
    #[test]
    fn refund_bounds(
        gross in 1..=i64::MAX,
        credit in 1..=i64::MAX,
        date in prop::sample::select(vec!["2026-01-30", "2026-01-31", "2026-02-01", "2027-01-31"])
    ) {
        let output = project(gross, vec![movement("r",date,credit)]);
        if date < "2026-01-31" {
            prop_assert_eq!(&output["error"]["code"], "refund_before_purchase");
        } else if credit > gross {
            prop_assert_eq!(&output["error"]["code"], "refund_exceeds_purchase");
        } else {
            let effects = &output["effects"];
            let net = (gross - credit).to_string();
            prop_assert_eq!(&effects["remaining"], &net);
            prop_assert_eq!(&effects["net_expense"], &net);
            if date == "2026-01-31" {
                prop_assert_eq!(&effects["envelope_outflow"], &net);
                prop_assert_eq!(&effects["available_credits"], &json!({}));
            } else {
                prop_assert_eq!(&effects["envelope_outflow"], &gross.to_string());
                prop_assert_eq!(&effects["available_credits"], &json!({"r":credit.to_string()}));
            }
        }
    }
}

#[test]
fn mixed_credit_only_offsets_the_linked_amount() {
    let snapshot = json!({"accounts":[{"id":1}],"groups":[{"id":1,"kind":"expense"},{"id":2,"kind":"income"}],"categories":[{"id":1,"groupId":1},{"id":2,"groupId":2}],"transactions":[
        {"id":1,"accountId":1,"date":"2026-03-01","categoryId":1,"amount":-500},
        {"id":2,"accountId":1,"date":"2026-03-02","amount":800,"splits":[
            {"id":10,"amount":300,"categoryId":2,"refundCategoryId":1,"refundOfId":1},
            {"id":11,"amount":500,"categoryId":2}]}]});
    let result: Value =
        serde_json::from_str(&calculate(&json!({"activity":snapshot}).to_string())).unwrap();
    assert_eq!(result["value"], json!({"2026-3-1":"-200","2026-3-2":"500"}));
    mfk::BudgetBasis::export(snapshot.to_string().as_bytes(), "2026-03").unwrap();
}
