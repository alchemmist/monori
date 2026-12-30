//! Filtered projections, facets and selection totals for the transaction table.
use super::{Filter, Ledger, Row};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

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
type Legs<'a> = BTreeMap<&'a str, Vec<&'a Row>>;
impl Ledger {
    pub fn table(&self, mut query: TableQuery) -> Table {
        // A private collection is an exact selection, unlike an ordinary
        // filter where a transfer may show its other leg for context.
        let collection = query.filter.ids.is_some();
        let mut legs = if query.transfers && !collection {
            self.transfer_legs()
        } else {
            Legs::new()
        };
        let mut groups = Vec::new();
        let mut seen = std::collections::BTreeSet::new();
        let mut table = Table {
            count: 0,
            total: 0,
            amount_bounds: None,
            transfer_count: 0,
            hidden_count: 0,
            amount: String::new(),
            selectable: 0,
            keys: Vec::new(),
            pairs: BTreeMap::new(),
        };

        let id = query.filter.normalize();
        let mut rows = self.table_rows(&query, id);
        let mut sum = 0i128;
        rows.retain(|row| table.include(row, &query, &mut seen, &mut legs, collection));
        table.count = rows.len();
        table.transfer_count = seen.len();
        for row in rows {
            sum += i128::from(row.amount);
            if let Some((id, out, incoming)) = transfer_pair(row, &legs) {
                if seen.remove(id) {
                    groups.push((out, Some(incoming)));
                }
                continue;
            }
            groups.push((row, None));
        }
        table.amount = sum.to_string();
        if let Some(sort) = &query.sort {
            groups.sort_by(|(a, ai), (b, bi)| {
                let order = match sort.column {
                    Column::Date => a.date.cmp(&b.date),
                    Column::Amount => ai.unwrap_or(a).amount.cmp(&bi.unwrap_or(b).amount),
                };
                match sort.direction {
                    Direction::Ascending => order,
                    Direction::Descending => order.reverse(),
                }
            });
        }
        table.expand(groups, &query, collection);
        table
    }
    fn transfer_legs(&self) -> Legs<'_> {
        let mut legs = Legs::new();
        for row in &self.rows {
            if let Some(id) = row.transfer_id.as_deref() {
                legs.entry(id).or_default().push(row);
            }
        }
        legs
    }
    fn table_rows<'a>(&'a self, query: &'a TableQuery, id: Option<i64>) -> Vec<&'a Row> {
        let visible_rows = self.positions(&query.filter, id);
        let mut rows = visible_rows
            .iter()
            .map(|pos| &self.rows[self.rows.len() - 1 - *pos as usize])
            .collect::<Vec<_>>();
        if !query.hidden.is_empty() {
            rows.extend(query.hidden.iter().filter(|row| {
                row.hidden
                    && !self.by_id.contains_key(&row.id)
                    && id.is_none_or(|target| target == row.id)
                    && query.filter.matches(row)
            }));
            rows.sort_by(|a, b| (&b.date, b.id).cmp(&(&a.date, a.id)));
        }
        rows
    }
}
impl Table {
    fn include<'a>(
        &mut self,
        row: &'a Row,
        query: &TableQuery,
        seen: &mut std::collections::BTreeSet<&'a str>,
        legs: &mut Legs<'a>,
        collection: bool,
    ) -> bool {
        let visible =
            (!row.hidden || query.show_hidden) && (query.transfers || row.transfer_id.is_none());
        if visible {
            self.total += 1;
            let bounds = self.amount_bounds.get_or_insert([row.amount; 2]);
            bounds[0] = bounds[0].min(row.amount);
            bounds[1] = bounds[1].max(row.amount);
        }
        if query.range[0].is_some_and(|min| row.amount < min)
            || query.range[1].is_some_and(|max| row.amount > max)
        {
            return false;
        }
        self.hidden_count += usize::from(row.hidden);
        if let Some(id) = row.transfer_id.as_deref() {
            seen.insert(id);
            if collection && visible {
                legs.entry(id).or_default().push(row);
            }
        }
        visible
    }
    fn expand(&mut self, groups: Vec<(&Row, Option<&Row>)>, query: &TableQuery, collection: bool) {
        for (row, partner) in groups {
            if let Some(incoming) = partner {
                let id = row.transfer_id.as_ref().unwrap();
                self.selectable += 1;
                self.pairs.insert(row.id.to_string(), id.clone());
                self.keys.extend([row.id, incoming.id]);
                if query.expanded.contains(id) {
                    self.keys.extend([-row.id, 0, -incoming.id, 0]);
                }
            } else {
                let selectable = row.transfer_id.is_none() || collection;
                self.selectable += usize::from(selectable);
                self.keys.extend([row.id, if selectable { 0 } else { -1 }]);
                if !row.splits.is_empty() && query.expanded.contains(&format!("s{}", row.id)) {
                    for i in 1..=row.splits.len() {
                        self.keys.extend([-row.id, i as i64]);
                    }
                }
            }
        }
    }
}
fn transfer_pair<'a>(row: &'a Row, legs: &Legs<'a>) -> Option<(&'a str, &'a Row, &'a Row)> {
    let id = row.transfer_id.as_deref()?;
    let [a, b] = legs.get(id)?.as_slice() else {
        return None;
    };
    let (out, incoming) = if a.amount < 0 { (*a, *b) } else { (*b, *a) };
    (out.amount < 0 && incoming.amount > 0).then_some((id, out, incoming))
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
