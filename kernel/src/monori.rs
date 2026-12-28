use crate::{Movement, model::*};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap as Map, BTreeSet};

#[derive(Deserialize, Default)]
#[serde(default, rename_all = "camelCase")]
pub(crate) struct Snapshot {
    accounts: Vec<Bank>,
    groups: Vec<Family>,
    categories: Vec<Envelope>,
    transactions: Vec<Transaction>,
    transactions_total: Option<usize>,
    budgets: Vec<Cell>,
    transfers: Vec<Pair>,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Bank {
    id: i64,
    #[serde(default)]
    off_budget: bool,
    currency: Option<String>,
    opening_balance: Option<i64>,
    opening_date: Option<String>,
}
#[derive(Deserialize)]
struct Family {
    id: i64,
    kind: Group,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Envelope {
    id: i64,
    group_id: i64,
    goal_target: Option<i64>,
    goal_target_date: Option<String>,
    #[serde(default)]
    archived: bool,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Pair {
    origin: Option<String>,
    #[serde(alias = "out_tx_id")]
    out_tx_id: i64,
    #[serde(alias = "in_tx_id")]
    in_tx_id: i64,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Part {
    id: Value,
    uid: Option<String>,
    category_id: i64,
    amount: i64,
}
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct Cell {
    category_id: i64,
    amount: i64,
    year: i32,
    month: u8,
}
#[derive(Deserialize, Default)]
#[serde(default, rename_all = "camelCase")]
struct Transaction {
    id: Option<i64>,
    account_id: i64,
    amount: i64,
    date: String,
    category_id: Option<i64>,
    source: Option<String>,
    description: String,
    transfer_id: Option<String>,
    refund_of_id: Option<i64>,
    refund_part_id: Option<String>,
    splits: Vec<Part>,
    hidden: bool,
    has_parts: bool,
}
pub(crate) fn budget_assignments(
    budgets: Vec<Cell>,
    kind: impl Fn(i64) -> Option<Group>,
) -> Vec<Assignment> {
    budgets
        .into_iter()
        .filter(|b| matches!(kind(b.category_id), Some(Group::Expense | Group::Goal)))
        .map(|b| Assignment {
            category: CategoryId(b.category_id.to_string()),
            period: format!("{:04}-{:02}", b.year, b.month),
            amount: b.amount.to_string(),
        })
        .collect()
}
fn opening(a: &Bank, first: Option<&str>, floor: Period) -> Period {
    let raw = a.opening_date.as_deref().or(first).unwrap_or_default();
    let mut parts = raw.split('-');
    let year = parts.next().unwrap_or_default();
    let month = parts.next().unwrap_or_default();
    if year.len() != 4 || month.len() > 2 {
        return floor;
    }
    Period::parse(&format!("{year}-{month:0>2}"))
        .unwrap_or(floor)
        .max(floor)
}
fn identity(v: &Value) -> Result<String> {
    match v {
        Value::String(s) if !s.is_empty() => Ok(s.clone()),
        Value::Number(n) if n.is_i64() => Ok(n.to_string()),
        _ => Err(err("missing_identity", "part")),
    }
}
impl Snapshot {
    pub(crate) fn attach(
        &mut self,
        rows: &[crate::ledger::Row],
    ) -> std::result::Result<(), String> {
        if !self.transactions.is_empty() || self.transactions_total != Some(rows.len()) {
            return Err("incomplete_snapshot".into());
        }
        self.transactions = rows
            .iter()
            .rev()
            .map(|row| Transaction {
                id: Some(row.id),
                account_id: row.account_id,
                amount: row.amount,
                date: row.date.clone(),
                category_id: row.category_id,
                source: Some(row.source.clone()),
                description: row.description.clone(),
                transfer_id: row.transfer_id.clone(),
                refund_of_id: row.refund_of_id,
                refund_part_id: row.refund_part_id.clone(),
                splits: row
                    .splits
                    .iter()
                    .map(|p| Part {
                        id: p.id.into(),
                        uid: p.uid.clone(),
                        category_id: p.category_id,
                        amount: p.amount,
                    })
                    .collect(),
                hidden: row.hidden,
                has_parts: false,
            })
            .collect();
        Ok(())
    }

    fn require_complete(&self) -> Result<()> {
        if self
            .transactions_total
            .is_some_and(|total| total > self.transactions.len())
        {
            return Err(err("incomplete_snapshot", "transactions"));
        }
        Ok(())
    }
    fn earliest(&self) -> Map<i64, &str> {
        let mut first = Map::new();
        for tx in &self.transactions {
            let d = first.entry(tx.account_id).or_insert(tx.date.as_str());
            *d = (*d).min(&tx.date);
        }
        first
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Input {
    pub snapshot: Snapshot,
    pub floor: String,
}
impl Input {
    pub fn load(self) -> Result<Book> {
        self.snapshot.book(Period::parse(&self.floor)?)
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum Utility {
    Decimal(String),
    Balances {
        snapshot: Snapshot,
        #[serde(default)]
        actual: Map<i64, i64>,
    },
    Reserve {
        purchases: Vec<(i64, i64, Vec<i64>)>,
        requests: Vec<(i64, Vec<i64>)>,
    },
    Eligible {
        credit: i64,
        purchases: Vec<(i64, Option<String>, i64)>,
        linked: Vec<(i64, Option<String>, i64)>,
    },
    Horizon {
        start: String,
        deadline: String,
    },
    Combine(Vec<(i32, u8, i64)>),
    Split {
        #[serde(default)]
        magnitudes: bool,
        total: i64,
        parts: Vec<i64>,
    },
    Allocation {
        parts: Vec<i64>,
        boundary: Option<(usize, i64)>,
        shift: Option<i64>,
    },
    Even {
        total: i64,
        count: u16,
    },
    Reshape {
        source: i64,
        recipient: i64,
        next: i64,
    },
    Merchant(String),
    RefundKeys(Vec<String>),
    Discipline {
        rows: Vec<PlanRow>,
        through: usize,
    },
    Openings {
        snapshot: Snapshot,
        floor: String,
    },
    Activity(Snapshot),
    Workbook(Snapshot),
    Annual(Map<String, [i64; 2]>),
}
mod utility;
fn amounts(sums: Map<String, i128>) -> Result<Value> {
    let values = sums
        .into_iter()
        .map(|(k, n)| Ok((k, money(n)?)))
        .collect::<Result<Map<_, _>>>()?;
    Ok(json!(values))
}

#[derive(Deserialize)]
pub(crate) struct PlanRow {
    id: i64,
    kind: Option<Group>,
    cells: Vec<(i64, i64, i64, Option<i64>)>,
}

mod snapshot;
