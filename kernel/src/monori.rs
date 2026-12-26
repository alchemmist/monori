use crate::{Movement, model::*};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap as Map, BTreeSet};

#[derive(Deserialize, Default)]
#[serde(default, rename_all = "camelCase")]
pub(crate) struct Snapshot {
    base_currency: Option<String>,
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
    opening_base_amount: Option<i64>,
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
    currency: Option<String>,
    amount: i64,
    base_amount: Option<i64>,
    account_amount: Option<i64>,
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
impl Transaction {
    fn valuation(&self) -> Valuation {
        Valuation {
            base: self.base_amount.unwrap_or(self.amount),
            account: self.account_amount.unwrap_or(self.amount),
        }
    }
    fn report_categories(&self, mut add: impl FnMut(i64, i64)) -> Result<()> {
        let base = self.valuation().base;
        if self.splits.is_empty() {
            if let Some(category) = self.category_id {
                add(category, base);
            }
        } else {
            let mut ratio = SplitRatio::default();
            for part in &self.splits {
                let value = ratio.allocate(part.amount, self.amount, base, "part")?;
                add(part.category_id, value * base.signum());
            }
        }
        Ok(())
    }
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
                currency: Some(row.currency.clone()),
                amount: row.amount,
                base_amount: row.base_amount,
                account_amount: row.account_amount,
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
    fn resolved_pairs(&self) -> Result<Map<i64, (i64, Option<i64>)>> {
        self.require_complete()?;
        let mut pairs = Map::new();
        if self.transfers.is_empty() {
            return Ok(pairs);
        }
        let accounts: Map<_, _> = self.accounts.iter().map(|a| (a.id, a)).collect();
        let off_budget =
            |t: &Transaction| accounts.get(&t.account_id).is_some_and(|a| a.off_budget);
        let mut legs: Map<_, _> = self
            .transfers
            .iter()
            .flat_map(|p| [p.out_tx_id, p.in_tx_id])
            .map(|id| (id, None))
            .collect();
        for t in &self.transactions {
            if let Some(slot) = t.id.and_then(|id| legs.get_mut(&id)) {
                *slot = Some(t);
            }
        }
        for pair in &self.transfers {
            let category = match (legs[&pair.out_tx_id], legs[&pair.in_tx_id]) {
                (Some(out), Some(credit)) => match (off_budget(out), off_budget(credit)) {
                    (true, false) => credit.category_id,
                    (false, true) => out.category_id,
                    _ => None,
                },
                _ => None,
            };
            if pairs
                .insert(pair.out_tx_id, (pair.in_tx_id, category))
                .is_some()
            {
                return Err(err("duplicate_transfer", &pair.out_tx_id.to_string()));
            }
        }
        Ok(pairs)
    }
    pub fn book(self, floor: Period) -> Result<Book> {
        let pairs = self.resolved_pairs()?;
        self.compile_book(floor, pairs)
    }
    fn compile_book(self, floor: Period, pairs: Map<i64, (i64, Option<i64>)>) -> Result<Book> {
        let currency = self
            .base_currency
            .clone()
            .or_else(|| self.accounts.iter().find_map(|a| a.currency.clone()))
            .unwrap_or_else(|| "RUB".into());
        let mut accounts = Map::new();
        let mut currencies = Map::new();
        let mut facts = Vec::new();
        let first = self.earliest();
        for a in &self.accounts {
            let id = a.id.to_string();
            let account = Account {
                id: AccountId(id.clone()),
                off_budget: a.off_budget,
            };
            if accounts.insert(a.id, account).is_some() {
                return Err(err("duplicate_account", &id));
            }
            let native = a.currency.as_ref().unwrap_or(&currency);
            currencies.insert(a.id, native);
            if let Some(amount) = a.opening_balance.filter(|n| *n != 0) {
                let p = opening(a, first.get(&a.id).copied(), floor);
                facts.push(Fact {
                    valuation: Some(Valuation {
                        base: a.opening_base_amount.unwrap_or(amount),
                        account: amount,
                    }),
                    movement: Movement {
                        id: format!("opening:{id}"),
                        account: id,
                        date: format!("{}-01", p.label()),
                        currency: native.clone(),
                        amount: amount.to_string(),
                    },
                    known: None,
                    source: None,
                    hidden: false,
                    description: String::new(),
                    operation: Some(Operation::OpeningBalance),
                });
            }
        }
        let groups: Map<_, _> = self
            .groups
            .into_iter()
            .map(|g| (GroupId(g.id.to_string()), g.kind))
            .collect();
        let mut kinds = Map::new();
        let mut categories = vec![];
        for c in self.categories {
            let id = CategoryId(c.id.to_string());
            let group = GroupId(c.group_id.to_string());
            let kind = *groups
                .get(&group)
                .ok_or_else(|| err("missing_group", &id.0))?;
            kinds.insert(c.id, kind);
            categories.push(Category {
                id,
                group,
                goal: c
                    .goal_target
                    .or((kind == Group::Goal).then_some(0))
                    .map(|n| n.to_string()),
                archived: c.archived,
                deadline: c.goal_target_date.filter(|v| !v.is_empty()),
            });
        }
        let assignments = budget_assignments(self.budgets, |id| kinds.get(&id).copied());
        let manual_pairs = self
            .transfers
            .iter()
            .filter(|pair| pair.origin.as_deref() == Some("manual"))
            .map(|pair| pair.out_tx_id.to_string())
            .collect();
        let mut isolated = BTreeSet::new();
        let mut legacy = BTreeSet::new();
        let linked: BTreeSet<_> = pairs.values().map(|&(credit, _)| credit).collect();
        let accepted: BTreeSet<_> = self
            .transactions
            .iter()
            .filter(|t| {
                !t.splits.is_empty() || t.category_id.is_some_and(|id| kinds.contains_key(&id))
            })
            .filter_map(|t| t.id)
            .collect();
        for (pos, t) in self.transactions.into_iter().enumerate() {
            let id = t.id.map_or_else(|| format!("row:{pos}"), |n| n.to_string());
            let account = t.account_id.to_string();
            let valuation = t.valuation();
            accounts.entry(t.account_id).or_insert_with(|| Account {
                id: AccountId(account.clone()),
                off_budget: false,
            });
            let date = t
                .date
                .get(..10)
                .ok_or_else(|| err("invalid_date", &id))?
                .to_owned();
            let operation = if let Some(&(j, category)) = t.id.and_then(|n| pairs.get(&n)) {
                Some(Operation::Transfer {
                    credit: FactId(j.to_string()),
                    fee: None,
                    category: category.map(|id| CategoryId(id.to_string())),
                })
            } else if t.id.is_some_and(|n| linked.contains(&n)) {
                None
            } else if t.transfer_id.is_some() || t.source.as_deref() == Some("transfer") {
                isolated.insert(id.clone());
                None
            } else if t.source.as_deref() == Some("adjustment") {
                Some(Operation::Adjustment)
            } else if let Some(p) = t.refund_of_id {
                if accepted.contains(&p) {
                    Some(Operation::Refund {
                        purchase: FactId(p.to_string()),
                        part: t.refund_part_id.map(PartId),
                    })
                } else if t.category_id.is_none() {
                    None
                } else {
                    return Err(err("missing_target", &id));
                }
            } else if let Some(kind) = t
                .splits
                .first()
                .map(|s| s.category_id)
                .or(t.category_id)
                .and_then(|n| kinds.get(&n))
            {
                let income = *kind == Group::Income;
                let mut parts = vec![];
                for part in t.splits {
                    if part.amount.signum() != t.amount.signum() {
                        return Err(err("invalid_allocation", &id));
                    }
                    parts.push(Allocation {
                        id: PartId(match part.uid {
                            Some(uid) if !uid.is_empty() => uid,
                            _ => identity(&part.id)?,
                        }),
                        category: CategoryId(part.category_id.to_string()),
                        amount: part.amount.unsigned_abs().to_string(),
                    });
                }
                let category = if parts.is_empty() {
                    t.category_id.map(|v| CategoryId(v.to_string()))
                } else {
                    None
                };
                if (t.amount > 0) != income {
                    legacy.insert(id.clone());
                }
                if t.amount == 0 {
                    None
                } else if income {
                    Some(Operation::Income { category, parts })
                } else {
                    Some(Operation::Expense { category, parts })
                }
            } else {
                None
            };
            facts.push(Fact {
                valuation: Some(valuation),
                movement: Movement {
                    id,
                    account,
                    date,
                    amount: t.amount.to_string(),
                    currency: t.currency.filter(|s| !s.is_empty()).unwrap_or_else(|| {
                        currencies
                            .get(&t.account_id)
                            .copied()
                            .unwrap_or(&currency)
                            .clone()
                    }),
                },
                operation,
                hidden: t.hidden,
                known: None,
                source: t.source,
                description: t.description,
            });
        }
        Book::compile_import(
            State {
                facts,
                currency,
                accounts: accounts.into_values().collect(),
                groups,
                categories,
                assignments,
            },
            &legacy,
            &isolated,
            &manual_pairs,
        )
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
impl Utility {
    pub fn run(self) -> Result<Value> {
        match self {
            Self::Workbook(snapshot) => {
                let mut sheets = crate::workbook::Sheets::default();
                for b in &snapshot.budgets {
                    sheets.assign(
                        b.category_id,
                        Period::parse(&format!("{:04}-{:02}", b.year, b.month))?,
                        b.amount,
                    );
                }
                let pairs = snapshot.resolved_pairs()?;
                let boundary: BTreeSet<_> = pairs
                    .iter()
                    .filter(|(_, (_, category))| category.is_some())
                    .flat_map(|(&out, &(credit, _))| [out, credit])
                    .collect();
                for t in snapshot.transactions.iter().filter(|t| {
                    t.transfer_id.is_some()
                        && !t.hidden
                        && !t.id.is_some_and(|id| boundary.contains(&id))
                }) {
                    let period = Period::of(day(t.date.get(..10).unwrap_or_default())?);
                    t.report_categories(|id, amount| {
                        sheets.record(&CategoryId(id.to_string()), period, amount);
                    })?;
                }
                snapshot
                    .compile_book(Period::parse("0001-01")?, pairs)?
                    .workbook(sheets)
            }
            Self::Balances { snapshot, actual } => {
                snapshot.require_complete()?;
                let mut balances: Map<_, _> = snapshot
                    .accounts
                    .into_iter()
                    .map(|a| (a.id, i128::from(a.opening_balance.unwrap_or_default())))
                    .collect();
                for t in snapshot.transactions {
                    let adjustment = t.source.as_deref() == Some("adjustment");
                    if (adjustment
                        || !t.hidden
                            && (t.category_id.is_some()
                                || t.has_parts
                                || !t.splits.is_empty()
                                || t.transfer_id.is_some()
                                || t.source.as_deref() == Some("transfer")))
                        && let Some(balance) = balances.get_mut(&t.account_id)
                    {
                        *balance += i128::from(t.valuation().account);
                    }
                }
                let mut out = Map::new();
                for (id, current) in balances {
                    let delta = actual
                        .get(&id)
                        .map(|target| money(i128::from(*target) - current))
                        .transpose()?;
                    out.insert(id, json!({"accepted":money(current)?,"delta":delta}));
                }
                Ok(json!(out))
            }
            Self::Discipline { rows, through } => {
                let mut output = vec![];
                let (mut hits, mut active, mut total, mut max) = (0i64, 0i64, 0i128, 0i128);
                let mut worst = Value::Null;
                for row in rows {
                    if matches!(row.kind, Some(Group::Income)) {
                        continue;
                    }
                    let mut cells = vec![];
                    let prior = active;
                    let mut overrun = 0;
                    for (i, (b, balance, out, net)) in row.cells.into_iter().enumerate() {
                        let (assigned, funds, spent) = if i > through {
                            (0, 0, 0)
                        } else {
                            (
                                b,
                                i128::from(balance) - i128::from(out),
                                net.map(i128::from).unwrap_or(-i128::from(out)),
                            )
                        };
                        if funds > 0 || spent > 0 {
                            active += 1;
                            hits += i64::from(spent <= funds);
                            overrun += (spent - funds.max(0)).max(0);
                        }
                        cells.push(json!({"budgeted":assigned.to_string(),"available":money(funds)?,"spent":money(spent)?,"ratio":crate::query::ratio(spent,funds.max(0))?,"unfunded":funds<=0&&spent>0}));
                    }
                    if active > prior {
                        output.push(json!({"id":row.id,"cells":cells}));
                    }
                    total += overrun;
                    if overrun > max {
                        max = overrun;
                        worst = json!({"id":row.id,"overrun":money(overrun)?});
                    }
                }
                Ok(
                    json!({"rows":output,"rate":crate::query::ratio(hits.into(),active.into())?,"worst":worst,"total":money(total)?}),
                )
            }
            Self::Reserve {
                purchases,
                requests,
            } => {
                let mut totals = Map::new();
                let mut capacity = Map::new();
                for (id, debit, linked) in purchases {
                    let amount = linked.iter().map(|n| i128::from(*n)).sum::<i128>();
                    if totals.insert(id, money(amount)?).is_some() {
                        return Err(err("duplicate_fact", &id.to_string()));
                    }
                    if debit < 0 && linked.iter().all(|n| *n > 0) {
                        capacity.insert(id, -i128::from(debit) - amount);
                    }
                }
                let mut targets = vec![];
                for (credit, candidates) in requests {
                    let n = i128::from(credit);
                    targets.push(candidates.into_iter().find(|id| {
                        if n > 0
                            && let Some(left) = capacity.get_mut(id)
                            && *left >= n
                        {
                            *left -= n;
                            true
                        } else {
                            false
                        }
                    }));
                }
                Ok(json!({"totals":totals,"targets":targets}))
            }
            Self::Eligible {
                credit,
                purchases,
                linked,
            } => {
                let mut used = Map::<_, i128>::new();
                for (id, part, n) in linked {
                    if n <= 0 {
                        return Err(err("invalid_credit", &id.to_string()));
                    }
                    *used.entry((id, part)).or_default() += i128::from(n);
                }
                let mut targets = Map::<i64, Vec<Option<String>>>::new();
                for (id, part, n) in purchases {
                    let reserved = used.get(&(id, part.clone())).copied().unwrap_or_default();
                    if credit > 0 && -i128::from(n) - reserved >= i128::from(credit) {
                        targets.entry(id).or_default().push(part);
                    }
                }
                Ok(json!(targets))
            }
            Self::Horizon { start, deadline } => Ok(json!(crate::api::horizon(
                Period::parse(&start)?,
                &deadline
            )?)),
            Self::Decimal(raw) => {
                let invalid = || err("invalid_amount", "decimal");
                let digits = raw.strip_prefix(['+', '-']).unwrap_or(&raw);
                let (whole, fraction) = digits.split_once('.').unwrap_or((digits, ""));
                if whole.is_empty()
                    || fraction.len() > 2
                    || raw.ends_with('.')
                    || !whole
                        .bytes()
                        .chain(fraction.bytes())
                        .all(|b| b.is_ascii_digit())
                {
                    return Err(invalid());
                }
                let minor = format!("{whole}{fraction:0<2}")
                    .parse::<i128>()
                    .map_err(|_| err("overflow", "decimal"))?;
                Ok(json!(money(if raw.starts_with('-') {
                    -minor
                } else {
                    minor
                })?))
            }
            Self::Allocation {
                mut parts,
                boundary,
                shift,
            } => {
                let invalid = || err("invalid_split", "allocation");
                if parts.len() < 2
                    || parts.iter().any(|&n| n <= 0)
                    || (boundary.is_some() && shift.is_some())
                {
                    return Err(invalid());
                }
                let last = parts.len() - 1;
                let (left, right, requested) = if let Some((index, position)) = boundary {
                    if index >= last {
                        return Err(invalid());
                    }
                    let current = parts[..=index].iter().map(|&n| i128::from(n)).sum::<i128>();
                    (index, index + 1, i128::from(position) - current)
                } else {
                    (0, last, i128::from(shift.unwrap_or_default()))
                };
                // Moving every divider by the same offset preserves all interior shares.
                let delta =
                    requested.clamp(1 - i128::from(parts[left]), i128::from(parts[right]) - 1);
                parts[left] = i64::try_from(i128::from(parts[left]) + delta)
                    .map_err(|_| err("overflow", "allocation"))?;
                parts[right] = i64::try_from(i128::from(parts[right]) - delta)
                    .map_err(|_| err("overflow", "allocation"))?;
                let mut stops = vec![];
                let mut sum = 0i128;
                for &part in &parts {
                    sum += i128::from(part);
                    stops.push(money(sum)?);
                }
                Ok(
                    json!({"parts":parts.iter().map(i64::to_string).collect::<Vec<_>>(),"stops":stops,"delta":money(delta)?}),
                )
            }
            Self::Even { total, count } => {
                if count == 0 {
                    return Ok(json!([]));
                }
                let gross = i128::from(total).abs();
                let base = gross / i128::from(count);
                let mut values = vec![money(base)?; usize::from(count)];
                values[usize::from(count - 1)] = money(gross - base * i128::from(count - 1))?;
                Ok(json!(values))
            }
            Self::Reshape {
                source,
                recipient,
                next,
            } => Ok(json!(money(
                i128::from(source) + i128::from(recipient) - i128::from(next)
            )?)),
            Self::Combine(cells) => {
                let mut sums = Map::new();
                for (year, month, amount) in cells {
                    let key = Period::parse(&format!("{year:04}-{month:02}"))?.label();
                    *sums.entry(key).or_default() += i128::from(amount);
                }
                amounts(sums)
            }
            Self::Split {
                total,
                parts,
                magnitudes,
            } => {
                let mut remainder = i128::from(total).abs();
                let mut signed = vec![];
                let mut valid = parts.len() >= 2 && total != 0;
                for part in parts {
                    let magnitude = i128::from(part).abs();
                    remainder -= magnitude;
                    signed.push(money(magnitude * i128::from(total.signum()))?);
                    valid &= part != 0 && (magnitudes || part.signum() == total.signum());
                }
                Ok(
                    json!({"signed":signed,"remainder":money(remainder)?,"valid":valid&&remainder==0}),
                )
            }
            Self::RefundKeys(descriptions) => Ok(json!(
                descriptions
                    .into_iter()
                    .map(|text| {
                        text.to_lowercase()
                            .split(|c: char| !matches!(c,'a'..='z'|'а'..='я'|'ё'))
                            .filter(|word| !matches!(*word, "" | "refund" | "return" | "возврат"))
                            .collect::<Vec<_>>()
                            .join(" ")
                    })
                    .collect::<Vec<_>>()
            )),
            Self::Merchant(description) => Ok(json!(crate::query::merchant(&description))),
            Self::Openings { snapshot, floor } => {
                snapshot.require_complete()?;
                let first = snapshot.earliest();
                let mut sums = Map::<String, i128>::new();
                let p = Period::parse(&floor)?;
                for a in &snapshot.accounts {
                    if a.off_budget {
                        continue;
                    }
                    if let Some(v) = a
                        .opening_base_amount
                        .or(a.opening_balance)
                        .filter(|n| *n != 0)
                    {
                        let period = opening(a, first.get(&a.id).copied(), p);
                        *sums
                            .entry(format!("{}-{}", period.0 / 12, period.0 % 12 + 1))
                            .or_default() += i128::from(v);
                    }
                }
                amounts(sums)
            }
            Self::Activity(snapshot) => {
                snapshot.require_complete()?;
                let mut sums = Map::<String, i128>::new();
                let dates: Map<_, _> = snapshot
                    .transactions
                    .iter()
                    .filter(|t| t.amount < 0)
                    .filter_map(|t| t.id.map(|id| (id, t.date.get(..7))))
                    .collect();
                for t in &snapshot.transactions {
                    if t.transfer_id.is_some() {
                        continue;
                    }
                    let p = Period::of(day(t.date.get(..10).unwrap_or_default())?);
                    let ym = format!("{}-{}", p.0 / 12, p.0 % 12 + 1);
                    t.report_categories(|category, n| {
                        let key = if t
                            .refund_of_id
                            .is_some_and(|i| dates.get(&i) != Some(&t.date.get(..7)))
                        {
                            format!("refund-{ym}")
                        } else {
                            format!("{ym}-{category}")
                        };
                        *sums.entry(key).or_default() += i128::from(n);
                    })?;
                }
                amounts(sums)
            }
            Self::Annual(series) => crate::query::annual(series),
        }
    }
}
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
