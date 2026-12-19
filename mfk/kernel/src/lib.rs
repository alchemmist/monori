#![forbid(unsafe_code)]

use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::BTreeMap;
use time::Date;
mod api;
mod journal;
mod model;
mod query;
pub use api::Session;

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Movement {
    id: String,
    account: String,
    date: String,
    currency: String,
    amount: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LinkedPurchase {
    purchase: Movement,
    category: String,
    refunds: Vec<Movement>,
}

#[derive(Debug, Serialize)]
struct Diagnostic {
    code: &'static str,
    fact: String,
}

impl Movement {
    fn error(&self, code: &'static str) -> Diagnostic {
        Diagnostic {
            code,
            fact: self.id.clone(),
        }
    }
    fn validate(&self) -> Result<(Date, i64), Diagnostic> {
        if self.account.is_empty() || self.id.is_empty() {
            return Err(self.error("missing_identity"));
        }
        if !currency(&self.currency) {
            return Err(self.error("invalid_currency"));
        }
        let date = Date::parse(
            &self.date,
            time::macros::format_description!("[year]-[month]-[day]"),
        )
        .map_err(|_| self.error("invalid_date"))?;
        let amount = model::minor(&self.amount, &self.id)?;
        Ok((date, amount))
    }
}

#[derive(Serialize)]
struct Effects {
    currency: String,
    category: String,
    gross: String,
    refunded: String,
    remaining: String,
    ledger: BTreeMap<String, String>,
    envelope_outflow: String,
    available_credits: BTreeMap<String, String>,
    economic_date: String,
    net_expense: String,
}

fn currency(s: &str) -> bool {
    s.len() == 3 && s.bytes().all(|c| c.is_ascii_uppercase())
}
fn deduct(
    remaining: i64,
    date: Date,
    posted: Date,
    credit: i64,
    r: &Movement,
) -> model::Result<i64> {
    if posted < date {
        return Err(r.error("refund_before_purchase"));
    }
    if credit <= 0 {
        return Err(r.error("invalid_credit"));
    }
    remaining
        .checked_sub(credit)
        .filter(|n| *n >= 0)
        .ok_or_else(|| r.error("refund_exceeds_purchase"))
}
fn project(input: LinkedPurchase) -> Result<Effects, Diagnostic> {
    let p = input.purchase;
    let (date, debit) = p.validate()?;
    if debit >= 0 || input.category.is_empty() {
        return Err(p.error("invalid_purchase"));
    }
    let gross = debit.checked_neg().ok_or_else(|| p.error("overflow"))?;
    let mut remaining = gross;
    let mut envelope = gross;
    let mut ledger = BTreeMap::from([(p.id.clone(), p.amount.clone())]);
    let mut available_credits = BTreeMap::new();
    let mut refunds = input.refunds;
    refunds.sort_by(|a, b| (&a.date, &a.id).cmp(&(&b.date, &b.id)));
    for r in &refunds {
        if ledger.insert(r.id.clone(), r.amount.clone()).is_some() {
            return Err(r.error("duplicate_fact"));
        }
    }
    for r in refunds {
        let (posted, credit) = r.validate()?;
        if r.currency != p.currency {
            return Err(r.error("currency_mismatch"));
        }
        remaining = deduct(remaining, date, posted, credit, &r)?;
        if (posted.year(), posted.month()) == (date.year(), date.month()) {
            envelope = envelope
                .checked_sub(credit)
                .ok_or_else(|| r.error("overflow"))?;
        } else {
            available_credits.insert(r.id, r.amount);
        }
    }
    let refunded = gross
        .checked_sub(remaining)
        .ok_or_else(|| p.error("overflow"))?;
    Ok(Effects {
        currency: p.currency,
        category: input.category,
        gross: gross.to_string(),
        refunded: refunded.to_string(),
        remaining: remaining.to_string(),
        ledger,
        envelope_outflow: envelope.to_string(),
        available_credits,
        economic_date: date.to_string(),
        net_expense: remaining.to_string(),
    })
}

pub fn calculate(input: &str) -> String {
    let Ok(facts) = serde_json::from_str(input) else {
        if let Ok(request) = serde_json::from_str(input) {
            return api::run(request).to_string();
        }
        return json!({"error":{"code":"invalid_request"}}).to_string();
    };
    match project(facts) {
        Ok(effects) => json!({"effects":effects}),
        Err(error) => json!({"error":error}),
    }
    .to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    fn movement(id: &str, date: &str, amount: i64) -> Movement {
        Movement {
            id: id.into(),
            account: "a".into(),
            currency: "RUB".into(),
            date: date.into(),
            amount: amount.to_string(),
        }
    }

    #[test]
    fn largest_representable_gross() {
        let effects = project(LinkedPurchase {
            purchase: movement("p", "2026-01-31", -i64::MAX),
            category: "food".into(),
            refunds: vec![],
        })
        .unwrap_or_else(|err| panic!("{}", err.code));
        assert_eq!(effects.gross, i64::MAX.to_string());
    }

    proptest! {
        #[test]
        fn refund_bounds(gross in 1..=i64::MAX, credit in 1..=i64::MAX, date in prop::sample::select(vec!["2026-01-30", "2026-01-31", "2026-02-01", "2027-01-31"])) {
            let purchased="2026-01-31";
            let output=project(LinkedPurchase{
                purchase:movement("p",purchased,-gross),
                category:"food".into(),
                refunds:vec![movement("r",date,credit)]
            });
            match output {
                Ok(effects)=>{
                    prop_assert!(date>=purchased && credit<=gross);
                    let net=(gross-credit).to_string();
                    prop_assert_eq!(&effects.remaining,&net);
                    prop_assert_eq!(&effects.net_expense,&net);
                    if date==purchased {
                        prop_assert_eq!(effects.envelope_outflow,net);
                        prop_assert!(effects.available_credits.is_empty());
                    } else {
                        prop_assert_eq!(effects.envelope_outflow,gross.to_string());
                        prop_assert_eq!(effects.available_credits,BTreeMap::from([("r".into(),credit.to_string())]));
                    }
                }
                Err(error) if date<purchased=>prop_assert_eq!(error.code,"refund_before_purchase"),
                Err(error)=>{prop_assert!(credit>gross);prop_assert_eq!(error.code,"refund_exceeds_purchase");}
            }
        }
    }
}
