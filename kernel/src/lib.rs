#![forbid(unsafe_code)]

use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::BTreeMap;
use time::Date;
mod api;
mod dashboard;
mod journal;
pub mod ledger;
mod model;
mod monori;
mod query;
mod workbook;
pub use api::Session;
pub use query::BudgetBasis;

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
        if let Ok(utility) = serde_json::from_str::<monori::Utility>(input) {
            return match utility.run() {
                Ok(value) => json!({"value":value}),
                Err(error) => json!({"error":error}),
            }
            .to_string();
        }
        return json!({"error":{"code":"invalid_request"}}).to_string();
    };
    match project(facts) {
        Ok(effects) => json!({"effects":effects}),
        Err(error) => json!({"error":error}),
    }
    .to_string()
}
