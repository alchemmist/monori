use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

const MAGIC: &[u8] = b"MFKL\x01";
const MAX_ROWS: usize = 5000;
#[derive(PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Split {
    pub id: i64,
    pub uid: Option<String>,
    pub category_id: i64,
    pub amount: i64,
    pub comment: String,
}
#[derive(PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Row {
    pub id: i64,
    pub date: String,
    pub amount: i64,
    pub description: String,
    pub mcc: String,
    pub comment: String,
    pub source: String,
    pub hidden: bool,
    pub bank_category: String,
    pub category_id: Option<i64>,
    pub account_id: i64,
    pub transfer_id: Option<String>,
    pub refund_of_id: Option<i64>,
    pub refund_part_id: Option<String>,
    pub refund_ids: Vec<i64>,
    #[serde(default)]
    pub currency: String,
    #[serde(default)]
    pub card: String,
    pub bank_url: Option<String>,
    pub splits: Vec<Split>,
    pub refund_amounts: BTreeMap<String, i64>,
}

#[derive(Serialize, Deserialize)]
pub struct Page {
    pub total: u32,
    pub rows: Vec<Row>,
}
impl Page {
    pub fn encode(&self) -> Result<Vec<u8>, String> {
        if self.rows.len() > MAX_ROWS {
            return Err("ledger_page_too_large".into());
        }
        let mut bytes = MAGIC.to_vec();
        bytes.extend(postcard::to_allocvec(self).map_err(|_| "invalid_ledger")?);
        Ok(bytes)
    }
    pub fn load(bytes: &[u8]) -> Result<Self, String> {
        let body = bytes.strip_prefix(MAGIC).ok_or("unsupported_ledger")?;
        let (page, rest) = postcard::take_from_bytes::<Self>(body).map_err(|_| "invalid_ledger")?;
        if !rest.is_empty() || page.rows.len() > MAX_ROWS {
            return Err("invalid_ledger".into());
        }
        Ok(page)
    }
    /// Transaction IDs and exclusive wire offsets. ID zero identifies the header.
    pub fn record_layout(bytes: &[u8]) -> Result<Vec<(i64, u32)>, String> {
        let body = bytes.strip_prefix(MAGIC).ok_or("unsupported_ledger")?;
        let ((_, count), mut tail) =
            postcard::take_from_bytes::<(u32, u32)>(body).map_err(|_| "invalid_ledger")?;
        if count as usize > MAX_ROWS || bytes.len() > u32::MAX as usize {
            return Err("ledger_page_too_large".into());
        }
        let mut ends = Vec::with_capacity(count as usize + 1);
        ends.push((0, (bytes.len() - tail.len()) as u32));
        for _ in 0..count {
            let (row, rest) =
                postcard::take_from_bytes::<Row>(tail).map_err(|_| "invalid_ledger")?;
            tail = rest;
            if row.id <= 0 {
                return Err("invalid_ledger".into());
            }
            ends.push((row.id, (bytes.len() - tail.len()) as u32));
        }
        if !tail.is_empty() {
            return Err("invalid_ledger".into());
        }
        Ok(ends)
    }
    /// Reassemble just the requested, independently authenticated SQLite rows.
    pub fn from_records(bytes: &[u8], count: u32) -> Result<Self, String> {
        if count as usize > MAX_ROWS {
            return Err("ledger_page_too_large".into());
        }
        let mut packet = MAGIC.to_vec();
        packet.extend(postcard::to_allocvec(&(count, count)).map_err(|_| "invalid_ledger")?);
        packet.extend(bytes);
        Self::load(&packet)
    }
    pub fn window(&self, offset: u32, limit: u32, category: Option<i64>) -> Vec<&Row> {
        self.rows
            .iter()
            .filter(|row| {
                category.is_none_or(|id| {
                    row.category_id == Some(id)
                        || row.splits.iter().any(|part| part.category_id == id)
                })
            })
            .skip(offset as usize)
            .take(limit as usize)
            .collect()
    }
}

#[derive(Default)]
pub struct Ledger {
    rows: Vec<Row>,
    by_id: BTreeMap<i64, usize>,
}

impl Ledger {
    pub fn append(&mut self, page: Page) -> Result<(), String> {
        let mut last = self.rows.last();
        let mut seen = std::collections::BTreeSet::new();
        for row in &page.rows {
            if self.by_id.contains_key(&row.id)
                || !seen.insert(row.id)
                || last.is_some_and(|prev| (&prev.date, prev.id) <= (&row.date, row.id))
            {
                return Err("ledger_page_changed".into());
            }
            last = Some(row);
        }
        for row in page.rows {
            self.by_id.insert(row.id, self.rows.len());
            self.rows.push(row);
        }
        Ok(())
    }
    pub fn lookup(&self, id: i64) -> Option<&Row> {
        self.by_id.get(&id).map(|pos| &self.rows[*pos])
    }
    pub fn window(&self, offset: u32, limit: u32) -> Vec<&Row> {
        self.rows
            .iter()
            .rev()
            .skip(offset as usize)
            .take(limit as usize)
            .collect()
    }
    pub fn balances(&self, metadata: &str) -> Result<String, String> {
        let mut action: crate::monori::Utility =
            serde_json::from_str(metadata).map_err(|_| "invalid_ledger_metadata")?;
        let crate::monori::Utility::Balances { snapshot, .. } = &mut action else {
            return Err("invalid_ledger_metadata".into());
        };
        snapshot.attach(&self.rows)?;
        action
            .run()
            .map(|value| value.to_string())
            .map_err(|e| serde_json::json!({"error":e}).to_string())
    }
    pub fn bounds(&self) -> Vec<String> {
        self.rows
            .last()
            .into_iter()
            .chain(self.rows.first())
            .map(|r| r.date.clone())
            .collect()
    }
    fn input(&self, metadata: &str) -> Result<crate::monori::Input, String> {
        let mut input: crate::monori::Input =
            serde_json::from_str(metadata).map_err(|_| "invalid_ledger_metadata")?;
        input.snapshot.attach(&self.rows)?;
        Ok(input)
    }
    pub fn budget_basis(&self, metadata: &str) -> Result<Vec<u8>, String> {
        let input = self.input(metadata)?;
        crate::BudgetBasis::encode(input.snapshot, &input.floor).map_err(|e| e.code.to_string())
    }
    pub fn session(&self, metadata: &str) -> Result<crate::Session, String> {
        crate::Session::from_input(self.input(metadata)?)
    }
}

#[derive(Default, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Filter {
    query: String,
    dates: Option<[String; 2]>,
    accounts: Vec<i64>,
    cards: Vec<String>,
    currencies: Vec<String>,
    account_currencies: Vec<(i64, String)>,
    categories: Vec<i64>,
    uncategorized: bool,
    ids: Option<std::collections::BTreeSet<i64>>,
}
impl Filter {
    fn normalize(&mut self) -> Option<i64> {
        self.query = self.query.trim().to_lowercase();
        let raw = self
            .query
            .strip_prefix('#')
            .filter(|v| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()))?;
        let id = raw.parse::<i64>().unwrap_or(-1);
        self.query.clear();
        Some(id)
    }
    fn matches(&self, row: &Row) -> bool {
        self.matches_scope(row)
            && self.matches_currency(row)
            && self.matches_category(row)
            && self.matches_text(row)
    }
    fn matches_scope(&self, row: &Row) -> bool {
        if self.ids.as_ref().is_some_and(|ids| !ids.contains(&row.id)) {
            return false;
        }
        if let Some([from, to]) = &self.dates {
            let day = row.date.get(..10).unwrap_or(&row.date);
            if day < from.as_str() || day > to.as_str() {
                return false;
            }
        }
        if !self.accounts.is_empty() && !self.accounts.contains(&row.account_id) {
            return false;
        }
        if !self.cards.is_empty() && !self.cards.contains(&row.card) {
            return false;
        }
        true
    }
    fn matches_currency(&self, row: &Row) -> bool {
        if !self.currencies.is_empty() {
            let currency = if row.currency.is_empty() {
                self.account_currencies
                    .iter()
                    .find(|(id, _)| *id == row.account_id)
                    .map_or("", |(_, code)| code.as_str())
            } else {
                row.currency.as_str()
            };
            if !self.currencies.iter().any(|c| c == currency) {
                return false;
            }
        }
        true
    }
    fn matches_category(&self, row: &Row) -> bool {
        if self.uncategorized || !self.categories.is_empty() {
            let unallocated = row.category_id.is_none() && row.splits.is_empty();
            if !(self.uncategorized && unallocated)
                && !row
                    .category_id
                    .is_some_and(|id| self.categories.contains(&id))
                && !row
                    .splits
                    .iter()
                    .any(|part| self.categories.contains(&part.category_id))
            {
                return false;
            }
        }
        true
    }
    fn matches_text(&self, row: &Row) -> bool {
        let contains = |s: &str| s.to_lowercase().contains(&self.query);
        self.query.is_empty()
            || contains(&row.description)
            || contains(&row.bank_category)
            || contains(&row.comment)
            || row.splits.iter().any(|part| contains(&part.comment))
    }
}
impl Ledger {
    pub fn select(&self, mut filter: Filter) -> Vec<u32> {
        let id = filter.normalize();
        self.positions(&filter, id)
    }
    fn positions(&self, filter: &Filter, id: Option<i64>) -> Vec<u32> {
        let position = |index: usize| (self.rows.len() - 1 - index) as u32;
        if let Some(id) = id {
            let index = self.by_id.get(&id);
            return index
                .filter(|&&i| filter.matches(&self.rows[i]))
                .map(|&i| position(i))
                .into_iter()
                .collect();
        }
        self.rows
            .iter()
            .enumerate()
            .filter(|(_, r)| filter.matches(r))
            .map(|(i, _)| position(i))
            .collect()
    }
}

const PATCH: &[u8] = b"MFKD\x01";
#[derive(Serialize, Deserialize)]
enum Change {
    Keep { start: u32, count: u32 },
    Replace(Box<Row>),
}
#[derive(Serialize, Deserialize)]
struct Delta {
    total: u32,
    changes: Vec<Change>,
}
impl Page {
    pub fn delta(base: &[u8], target: &[u8]) -> Result<Vec<u8>, String> {
        let before = Self::load(base)?;
        let after = Self::load(target)?;
        let index: BTreeMap<_, _> = before
            .rows
            .iter()
            .enumerate()
            .map(|(i, r)| (r.id, i))
            .collect();
        let mut changes = Vec::new();
        for row in after.rows {
            if let Some(&i) = index.get(&row.id)
                && before.rows[i] == row
            {
                if let Some(Change::Keep { start, count }) = changes.last_mut()
                    && *start + *count == i as u32
                {
                    *count += 1;
                } else {
                    changes.push(Change::Keep {
                        start: i as u32,
                        count: 1,
                    });
                }
            } else {
                changes.push(Change::Replace(Box::new(row)));
            }
        }
        let mut bytes = PATCH.to_vec();
        bytes.extend(
            postcard::to_allocvec(&Delta {
                total: after.total,
                changes,
            })
            .map_err(|_| "invalid_delta")?,
        );
        Ok(bytes)
    }
    pub fn apply(base: &[u8], delta: &[u8]) -> Result<Vec<u8>, String> {
        let patch = Delta::decode(delta)?;
        let mut old: Vec<_> = Self::load(base)?.rows.into_iter().map(Some).collect();
        let mut rows = Vec::new();
        for change in patch.changes {
            match change {
                Change::Keep { start, count } => {
                    let end = start.checked_add(count).ok_or("invalid_delta")?;
                    let slice = old
                        .get_mut(start as usize..end as usize)
                        .ok_or("invalid_delta")?;
                    for entry in slice {
                        rows.push(entry.take().ok_or("invalid_delta")?);
                    }
                }
                Change::Replace(row) => rows.push(*row),
            }
        }
        Self {
            total: patch.total,
            rows,
        }
        .encode()
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TableQuery {
    filter: Filter,
    range: [Option<i64>; 2],
    transfers: bool,
    #[serde(default)]
    hidden: Vec<Row>,
    #[serde(default)]
    show_hidden: bool,
    expanded: std::collections::BTreeSet<String>,
    sort: Option<TableSort>,
}
#[derive(Deserialize)]
struct TableSort {
    column: Column,
    direction: Direction,
}
#[derive(Deserialize)]
enum Column {
    Date,
    Amount,
}
#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Direction {
    Ascending,
    Descending,
}
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Table {
    pub count: usize,
    total: usize,
    amount_bounds: Option<[i64; 2]>,
    transfer_count: usize,
    hidden_count: usize,
    amount: String,
    selectable: usize,
    #[serde(skip)]
    pub keys: Vec<i64>,
    pairs: BTreeMap<String, String>,
}
#[derive(Serialize)]
pub struct Facets<'a> {
    cards: std::collections::BTreeSet<&'a str>,
    currencies: std::collections::BTreeSet<&'a str>,
    accounts: std::collections::BTreeSet<i64>,
    refunds: Vec<&'a Row>,
}
impl Ledger {
    /// Physical positions in newest-first page order, including transfer legs
    /// which the default table omits.
    pub fn physical_positions(&self, keys: &[i64]) -> Result<Vec<u32>, String> {
        keys.as_chunks::<2>()
            .0
            .iter()
            .map(|key| {
                self.by_id
                    .get(&key[0])
                    .map(|pos| *pos as u32)
                    .ok_or_else(|| "unknown_ledger_row".into())
            })
            .collect()
    }
    pub fn category_usage(&self) -> Vec<(i64, u32)> {
        let mut counts = BTreeMap::new();
        for row in &self.rows {
            if row.splits.is_empty() {
                if let Some(id) = row.category_id {
                    *counts.entry(id).or_default() += 1;
                }
            } else {
                for part in &row.splits {
                    *counts.entry(part.category_id).or_default() += 1;
                }
            }
        }
        counts.into_iter().collect()
    }
    pub fn facets(&self) -> Facets<'_> {
        let mut result = Facets {
            cards: Default::default(),
            currencies: Default::default(),
            accounts: Default::default(),
            refunds: Vec::new(),
        };
        for row in &self.rows {
            if !row.card.is_empty() {
                result.cards.insert(&row.card);
            }
            if row.currency.is_empty() {
                result.accounts.insert(row.account_id);
            } else {
                result.currencies.insert(&row.currency);
            }
            if !row.refund_ids.is_empty() || row.refund_of_id.is_some() {
                result.refunds.push(row);
            }
        }
        result
    }
}

#[derive(Serialize)]
pub struct Selection {
    amount: String,
    splittable: bool,
}
impl Ledger {
    pub fn selection(&self, ids: &[i64]) -> Result<Selection, String> {
        let mut sum = 0i128;
        let mut splittable = true;
        for &id in ids {
            let row = self.lookup(id).ok_or("unknown_ledger_row")?;
            sum += i128::from(row.amount);
            splittable &= !row.hidden
                && row.transfer_id.is_none()
                && row.amount.unsigned_abs() >= 2
                && row.refund_of_id.is_none()
                && row.refund_ids.is_empty();
        }
        Ok(Selection {
            amount: sum.to_string(),
            splittable,
        })
    }
}
impl Delta {
    fn decode(delta: &[u8]) -> Result<Self, String> {
        let body = delta.strip_prefix(PATCH).ok_or("unsupported_delta")?;
        let (patch, rest) =
            postcard::take_from_bytes::<Delta>(body).map_err(|_| "invalid_delta")?;
        if !rest.is_empty() || patch.changes.len() > MAX_ROWS {
            return Err("invalid_delta".into());
        }
        Ok(patch)
    }
}
mod table;
