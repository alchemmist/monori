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
    pub fn session(&self, metadata: &str) -> Result<crate::Session, String> {
        let mut input: crate::monori::Input =
            serde_json::from_str(metadata).map_err(|_| "invalid_ledger_metadata")?;
        input.snapshot.attach(&self.rows)?;
        crate::Session::from_input(input)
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
}
impl Filter {
    fn matches(&self, row: &Row) -> bool {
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
        filter.query = filter.query.trim().to_lowercase();
        let position = |index: usize| (self.rows.len() - 1 - index) as u32;
        if let Some(id) = filter
            .query
            .strip_prefix('#')
            .filter(|v| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()))
        {
            let index = id.parse::<i64>().ok().and_then(|id| self.by_id.get(&id));
            filter.query.clear();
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
        let body = delta.strip_prefix(PATCH).ok_or("unsupported_delta")?;
        let (patch, rest) =
            postcard::take_from_bytes::<Delta>(body).map_err(|_| "invalid_delta")?;
        if !rest.is_empty() || patch.changes.len() > MAX_ROWS {
            return Err("invalid_delta".into());
        }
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
