//! Historical workbook columns use a calendar-year running balance, not envelope carry.
use crate::model::*;
use serde_json::{Value, json};
use std::collections::{BTreeMap as Map, BTreeSet};

#[derive(Default)]
pub(crate) struct Sheets {
    years: BTreeSet<i32>,
    cells: Map<(CategoryId, Period), [i128; 2]>,
    economic: Map<i32, Map<CategoryId, i128>>,
}
impl Sheets {
    pub fn assign(&mut self, category: i64, period: Period, n: i64) {
        self.years.insert(period.0 / 12);
        self.cells
            .entry((CategoryId(category.to_string()), period))
            .or_default()[0] = n.into();
    }
    pub fn record(&mut self, id: &CategoryId, p: Period, signed: i64, net: i64) {
        let year = p.0 / 12;
        self.years.insert(year);
        self.cells.entry((id.clone(), p)).or_default()[1] += i128::from(signed);
        *self
            .economic
            .entry(year)
            .or_default()
            .entry(id.clone())
            .or_default() += i128::from(net);
    }
    pub fn output(self, book: &Book, monthly: Value) -> Result<Value> {
        let mut years = Map::new();
        for year in self.years {
            let mut rows = Map::new();
            let mut summary = [[0i128; 2]; 12];
            for (id, kind) in &book.categories {
                let mut cells = [[0i128; 2]; 12];
                for (i, cell) in cells.iter_mut().enumerate() {
                    *cell = self
                        .cells
                        .get(&(id.clone(), Period(year * 12 + i as i32)))
                        .copied()
                        .unwrap_or_default();
                    if *kind == Group::Expense {
                        cell[1] = -cell[1];
                        summary[i][0] += cell[0];
                        summary[i][1] += cell[1];
                    }
                }
                rows.insert(id, line(cells)?);
            }
            years.insert(year, json!({"categories":rows,"summary":line(summary)?}));
        }
        let mut totals = Map::new();
        for (year, categories) in self.economic {
            totals.insert(
                year,
                categories
                    .into_iter()
                    .map(|(id, n)| Ok((id, money(n)?)))
                    .collect::<Result<Map<_, _>>>()?,
            );
        }
        Ok(json!({"years":years,"totals":totals,"monthly":monthly}))
    }
}
fn line(cells: [[i128; 2]; 12]) -> Result<Value> {
    let (mut balance, mut total) = (0, 0);
    let mut values = vec![];
    for [budgeted, out] in cells {
        total += out;
        balance += budgeted - out;
        values.push([money(budgeted)?, money(out)?, money(balance)?]);
    }
    // Match the workbook's round-to-nearest, ties-to-even without floating point.
    let q = total / 12;
    let r = (total % 12).abs();
    let average = q + if r > 6 || (r == 6 && q % 2 != 0) {
        total.signum()
    } else {
        0
    };
    Ok(json!({"cells":values,"total":money(total)?,"average":money(average)?}))
}
