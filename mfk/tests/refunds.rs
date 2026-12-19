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
