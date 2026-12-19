#![forbid(unsafe_code)]

use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::BTreeMap;
use time::{Date, macros::format_description};

#[derive(Deserialize)]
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

#[derive(Serialize)]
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
        if self.currency.len() != 3 || !self.currency.bytes().all(|c| c.is_ascii_uppercase()) {
            return Err(self.error("invalid_currency"));
        }
        let date = Date::parse(&self.date, format_description!("[year]-[month]-[day]"))
            .map_err(|_| self.error("invalid_date"))?;
        let amount = self
            .amount
            .parse::<i64>()
            .map_err(|_| self.error("invalid_minor_units"))?;
        if amount.to_string() != self.amount {
            return Err(self.error("invalid_minor_units"));
        }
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
    for r in refunds {
        let (posted, credit) = r.validate()?;
        if r.currency != p.currency {
            return Err(r.error("currency_mismatch"));
        }
        if posted < date {
            return Err(r.error("refund_before_purchase"));
        }
        if credit <= 0 {
            return Err(r.error("invalid_credit"));
        }
        if ledger.contains_key(&r.id) {
            return Err(r.error("duplicate_fact"));
        }
        remaining = remaining
            .checked_sub(credit)
            .filter(|n| *n >= 0)
            .ok_or_else(|| r.error("refund_exceeds_purchase"))?;
        if (posted.year(), posted.month()) == (date.year(), date.month()) {
            envelope = envelope
                .checked_sub(credit)
                .ok_or_else(|| r.error("overflow"))?;
        } else {
            available_credits.insert(r.id.clone(), r.amount.clone());
        }
        ledger.insert(r.id, r.amount);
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

    proptest! {
        #[test]
        fn refund_bounds(gross in 1..=i64::MAX, credit in 1..=i64::MAX){
            let movement=|id:&str,amount:i64|Movement{id:id.into(),account:"a".into(),currency:"RUB".into(),date:"2026-01-31".into(),amount:amount.to_string()};
            let output=project(LinkedPurchase{purchase:movement("p",-gross),category:"food".into(),refunds:vec![movement("r",credit)]});
            match output {
                Ok(effects)=>{
                    prop_assert!(credit<=gross);
                    prop_assert_eq!(&effects.envelope_outflow,&effects.net_expense);
                    prop_assert_eq!(effects.remaining,(gross-credit).to_string());
                }
                Err(error)=>{prop_assert!(credit>gross);prop_assert_eq!(error.code,"refund_exceeds_purchase");}
            }
        }
    }
}
