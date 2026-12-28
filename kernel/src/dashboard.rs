//! Dashboard windows are explicit. Missing buckets carry the last cumulative net.
use crate::{model::*, query::ratio};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::BTreeMap as Map;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Dashboard {
    pub today: String,
    pub account: Option<AccountId>,
    pub cumulative: Vec<String>,
    pub stack: Vec<String>,
}
#[derive(Default)]
pub(crate) struct Timeline {
    cash: Map<String, i128>,
    groups: Map<String, Map<GroupId, i128>>,
}
impl Timeline {
    pub fn record(&mut self, date: &str, group: &GroupId, income: bool, n: i64) {
        for key in [&date[..7], date] {
            *self.cash.entry(key.into()).or_default() += if income {
                i128::from(n)
            } else {
                -i128::from(n)
            };
            if !income {
                *self
                    .groups
                    .entry(key.into())
                    .or_default()
                    .entry(group.clone())
                    .or_default() += i128::from(n);
            }
        }
    }
    pub fn output(&self, request: &Dashboard, monthly: &Map<Period, [i128; 2]>) -> Result<Value> {
        let date = day(&request.today)?;
        let now = Period::of(date);
        request.validate_windows()?;
        let mut running = 0;
        let mut cumulative = Map::new();
        for key in &request.cumulative {
            running += self.cash.get(key).copied().unwrap_or_default();
            cumulative.insert(key, money(running)?);
        }
        let mut groups = Map::new();
        for key in &request.stack {
            if let Some(bucket) = self.groups.get(key) {
                groups.insert(
                    key,
                    bucket
                        .iter()
                        .map(|(id, n)| Ok((id, money(*n)?)))
                        .collect::<Result<Map<_, _>>>()?,
                );
            }
        }
        let (rates, year_net, all_net) = net_by_month(monthly, date.year())?;
        let (mut earned, mut spent, mut count) = (0, 0, 0);
        for (_, [income, expense]) in monthly.range(..now).rev().take(12) {
            earned += income;
            spent += expense;
            count += 1;
        }
        let expense = |p| monthly.get(&p).map_or(0, |v| v[1]);
        let current = expense(now);
        let days = i128::from(date.month().length(date.year()));
        let elapsed = i128::from(date.day());
        Ok(
            json!({"cumulative":cumulative,"groups":groups,"rates":rates,"netYtd":money(year_net)?,"saved12":money(earned-spent)?,"savings":ratio(earned-spent,earned.max(0))?,"average":ratio(spent,count)?,"runway":ratio(all_net*count,spent.max(0))?,"current":money(current)?,"previous":money(expense(Period(now.0-1)))?,"daily":ratio(current,elapsed)?,"forecast":ratio(current*days,elapsed)?}),
        )
    }
}
impl Dashboard {
    fn validate_windows(&self) -> Result<()> {
        for keys in [&self.cumulative, &self.stack] {
            if keys
                .windows(2)
                .any(|k| k[0] >= k[1] || k[0].len() != k[1].len())
            {
                return Err(err("invalid_range", "dashboard"));
            }
            for key in keys {
                if key.len() == 7 {
                    Period::parse(key)?;
                } else {
                    day(key)?;
                }
            }
        }
        Ok(())
    }
}
fn net_by_month(
    monthly: &Map<Period, [i128; 2]>,
    year: i32,
) -> Result<(Map<String, Value>, i128, i128)> {
    let mut rates = Map::new();
    let (mut year_net, mut all_net) = (0, 0);
    for (p, [income, expense]) in monthly {
        let net = income - expense;
        all_net += net;
        if p.0 / 12 == year {
            year_net += net;
        }
        rates.insert(p.label(), ratio(net, (*income).max(0))?);
    }
    Ok((rates, year_net, all_net))
}
