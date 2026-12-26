use crate::{Diagnostic, Movement};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap as Map, BTreeSet};
use time::{Date, macros::format_description};

pub(crate) type Result<T> = std::result::Result<T, Diagnostic>;
pub(crate) fn err(code: &'static str, fact: &str) -> Diagnostic {
    Diagnostic {
        code,
        fact: fact.into(),
    }
}
pub(crate) fn checked(value: i128) -> Result<i64> {
    i64::try_from(value).map_err(|_| err("overflow", "projection"))
}
pub(crate) fn money(value: i128) -> Result<String> {
    Ok(checked(value)?.to_string())
}
pub(crate) fn minor(s: &str, id: &str) -> Result<i64> {
    s.parse::<i64>()
        .ok()
        .filter(|n| n.to_string() == s)
        .ok_or_else(|| err("invalid_minor_units", id))
}
pub(crate) fn day(s: &str) -> Result<Date> {
    Date::parse(s, format_description!("[year]-[month]-[day]"))
        .ok()
        .filter(|d| d.year() > 0 && s.len() == 10)
        .ok_or_else(|| err("invalid_date", s))
}
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Debug, Serialize, Deserialize)]
pub(crate) struct Period(pub i32);
impl Period {
    pub fn of(d: Date) -> Self {
        Self(d.year() * 12 + i32::from(d.month() as u8) - 1)
    }
    pub fn parse(s: &str) -> Result<Self> {
        day(&format!("{s}-01"))
            .map(Self::of)
            .map_err(|_| err("invalid_period", s))
    }
    pub fn label(self) -> String {
        format!("{:04}-{:02}", self.0 / 12, self.0 % 12 + 1)
    }
}
macro_rules! identity {
    ($($id:ident),*) => { $(
        #[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
        #[serde(try_from = "String")]
        pub(crate) struct $id(pub String);
        impl TryFrom<String> for $id {
            type Error = &'static str;
            fn try_from(s: String) -> std::result::Result<Self, Self::Error> {
                if s.trim().is_empty() { Err("empty identity") } else { Ok(Self(s)) }
            }
        }
    )* }
}
identity!(AccountId, CategoryId, GroupId, FactId, PartId);
#[derive(Clone, Serialize)]
pub(crate) struct Account {
    pub id: AccountId,
    pub off_budget: bool,
}
impl<'de> Deserialize<'de> for Account {
    fn deserialize<D: serde::Deserializer<'de>>(
        deserializer: D,
    ) -> std::result::Result<Self, D::Error> {
        #[derive(Deserialize)]
        #[serde(untagged, deny_unknown_fields)]
        enum Input {
            Legacy(AccountId),
            Record {
                id: AccountId,
                #[serde(default, alias = "offBudget")]
                off_budget: bool,
            },
        }
        Ok(match Input::deserialize(deserializer)? {
            Input::Legacy(id) => Self {
                id,
                off_budget: false,
            },
            Input::Record { id, off_budget } => Self { id, off_budget },
        })
    }
}
#[derive(Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Group {
    Income,
    Expense,
    Goal,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Category {
    pub id: CategoryId,
    pub group: GroupId,
    pub goal: Option<String>,
    pub deadline: Option<String>,
    #[serde(default)]
    pub archived: bool,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Allocation {
    pub id: PartId,
    pub category: CategoryId,
    pub amount: String,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum Operation {
    Income {
        category: Option<CategoryId>,
        #[serde(default)]
        parts: Vec<Allocation>,
    },
    Expense {
        category: Option<CategoryId>,
        #[serde(default)]
        parts: Vec<Allocation>,
    },
    Refund {
        purchase: FactId,
        part: Option<PartId>,
    },
    Transfer {
        credit: FactId,
        fee: Option<Allocation>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        category: Option<CategoryId>,
    },
    Adjustment,
    OpeningBalance,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Fact {
    // Only the Monori adapter supplies dated valuations. Standalone facts stay single-currency.
    #[serde(skip)]
    pub valuation: Option<Valuation>,
    pub movement: Movement,
    pub operation: Option<Operation>,
    pub known: Option<String>,
    pub source: Option<String>,
    #[serde(default)]
    pub hidden: bool,
    #[serde(default)]
    pub description: String,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Assignment {
    pub category: CategoryId,
    pub period: String,
    pub amount: String,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct State {
    pub currency: String,
    pub accounts: Vec<Account>,
    #[serde(deserialize_with = "groups")]
    pub groups: Map<GroupId, Group>,
    pub categories: Vec<Category>,
    pub facts: Vec<Fact>,
    #[serde(default)]
    pub assignments: Vec<Assignment>,
}
impl State {
    pub fn account(&self, id: &str) -> Option<&Account> {
        self.accounts
            .binary_search_by(|account| account.id.0.as_str().cmp(id))
            .ok()
            .map(|index| &self.accounts[index])
    }
}
#[derive(Clone, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub(crate) struct Context {
    pub as_of: String,
    pub known_at: String,
    pub from: String,
    pub account: Option<AccountId>,
    pub category: Option<CategoryId>,
    #[serde(default)]
    pub explain: bool,
    #[serde(default)]
    pub journal: bool,
    #[serde(default)]
    pub activity: bool,
    pub limit: Option<u32>,
    pub through: Option<String>,
}
#[derive(Clone)]
pub(crate) struct Valuation {
    pub base: i64,
    pub account: i64,
}

// Round the cumulative allocation to nearest, ties to even. Differences between
// successive boundaries preserve the total even when a part rounds to zero.
#[derive(Default)]
pub(crate) struct SplitRatio {
    cumulative: i128,
    allocated: i128,
}
impl SplitRatio {
    pub fn allocate(&mut self, part: i64, total: i64, base: i64, id: &str) -> Result<i64> {
        let total = i128::from(total).abs();
        self.cumulative += i128::from(part).abs();
        if total == 0 || self.cumulative > total {
            return Err(err("split_mismatch", id));
        }
        let product = self.cumulative * i128::from(base).abs();
        let mut next = product / total;
        let twice = 2 * (product % total);
        if twice > total || (twice == total && next % 2 != 0) {
            next += 1;
        }
        let value = next - self.allocated;
        self.allocated = next;
        checked(value)
    }
}

#[derive(Clone)]
pub(crate) struct Magnitude(i64);
impl Magnitude {
    pub fn get(&self) -> i64 {
        self.0
    }
}
#[derive(Clone)]
pub(crate) struct Row {
    pub fact: usize,
    pub part: Option<PartId>,
    pub category: CategoryId,
    pub income: bool,
    pub reversed: bool,
    pub gross: Magnitude,
    pub remaining: i64,
    pub refunds: Vec<usize>,
}
#[derive(Clone)]
pub(crate) struct Money(i64);
impl Money {
    pub fn minor(&self) -> i64 {
        self.0
    }
}
#[derive(Clone)]
pub(crate) struct Entry {
    pub date: Date,
    pub known: Date,
    pub amount: Money,
    pub reported: Money,
    pub off_budget: bool,
    pub budget_income: bool,
    pub peer: Option<usize>,
    pub isolated: bool,
    pub target: Option<usize>,
    pub fee: i64,
}
pub(crate) type Cells = Map<(Period, CategoryId), i64>;
pub(crate) struct Book {
    pub state: State,
    pub cache: std::sync::OnceLock<crate::query::Summary>,
    pub entries: Vec<Entry>,
    pub rows: Vec<Row>,
    pub cells: Cells,
    pub categories: Map<CategoryId, Group>,
}
impl Book {
    pub fn assignments(
        categories: &Map<CategoryId, Group>,
        assignments: &[Assignment],
    ) -> Result<Cells> {
        let mut cells = Map::new();
        for a in assignments {
            if !matches!(
                categories.get(&a.category),
                Some(Group::Expense | Group::Goal)
            ) {
                return Err(err("invalid_assignment", &a.category.0));
            }
            if cells
                .insert(
                    (Period::parse(&a.period)?, a.category.clone()),
                    minor(&a.amount, &a.category.0)?,
                )
                .is_some()
            {
                return Err(err("duplicate_assignment", &a.category.0));
            }
        }
        Ok(cells)
    }
    pub fn compile(state: State) -> Result<Self> {
        Self::compile_import(state, &BTreeSet::new(), &BTreeSet::new(), &BTreeSet::new())
    }
    pub fn compile_import(
        mut state: State,
        legacy: &BTreeSet<String>,
        isolated: &BTreeSet<String>,
        manual_pairs: &BTreeSet<String>,
    ) -> Result<Self> {
        if !crate::currency(&state.currency) {
            return Err(err("invalid_currency", &state.currency));
        }
        state.accounts.sort_by(|a, b| a.id.cmp(&b.id));
        state.categories.sort_by_key(|c| c.id.clone());
        state.facts.sort_by(|a, b| {
            (&a.movement.date, &a.movement.id).cmp(&(&b.movement.date, &b.movement.id))
        });
        state
            .assignments
            .sort_by(|a, b| (&a.period, &a.category).cmp(&(&b.period, &b.category)));
        if state
            .accounts
            .windows(2)
            .any(|pair| pair[0].id == pair[1].id)
        {
            return Err(err("duplicate_account", "accounts"));
        }
        let mut categories = Map::new();
        for c in &state.categories {
            if let Some(date) = &c.deadline {
                day(date)?;
            }
            let kind = *state
                .groups
                .get(&c.group)
                .ok_or_else(|| err("missing_group", &c.id.0))?;
            if categories.insert(c.id.clone(), kind).is_some() {
                return Err(err("duplicate_category", &c.id.0));
            }
            if let Some(target) = &c.goal
                && (kind == Group::Income || minor(target, &c.id.0)? < 0)
            {
                return Err(err("invalid_goal", &c.id.0));
            }
        }
        let cells = Self::assignments(&categories, &state.assignments)?;
        // Monori allocates converted minor units in snapshot order, not by random part UID.
        for f in state.facts.iter_mut().filter(|f| f.valuation.is_none()) {
            if let Some(Operation::Income { parts, .. } | Operation::Expense { parts, .. }) =
                &mut f.operation
            {
                parts.sort_by(|x, y| x.id.cmp(&y.id))
            }
        }
        let mut ids = Map::new();
        for (i, f) in state.facts.iter().enumerate() {
            if ids.insert(&f.movement.id, i).is_some() {
                return Err(f.movement.error("duplicate_fact"));
            }
        }
        let mut entries = Vec::new();
        for f in &state.facts {
            let m = &f.movement;
            if m.id.trim().is_empty() {
                return Err(m.error("missing_identity"));
            }

            let account = state
                .account(&m.account)
                .ok_or_else(|| m.error("missing_account"))?;
            let (date, amount) = m.validate()?;
            if date.year() <= 0 || m.date.len() != 10 {
                return Err(m.error("invalid_date"));
            }
            if amount == i64::MIN && !matches!(f.operation, None | Some(Operation::Transfer { .. }))
            {
                return Err(m.error("overflow"));
            }
            if f.valuation.is_none() && m.currency != state.currency {
                return Err(m.error("currency_mismatch"));
            }
            let reported = f.valuation.as_ref().map_or(amount, |v| v.base);
            if reported != 0 && reported.signum() != amount.signum() {
                return Err(m.error("invalid_sign"));
            }
            let known = f.known.as_deref().map(day).transpose()?.unwrap_or(date);
            entries.push(Entry {
                date,
                known,
                amount: Money(amount),
                reported: Money(reported),
                off_budget: account.off_budget,
                budget_income: !account.off_budget
                    && matches!(f.operation, Some(Operation::Income { .. })),
                peer: None,
                isolated: isolated.contains(&m.id),
                target: None,
                fee: 0,
            });
        }
        let mut rows = Vec::new();
        let mut targets = Map::new();
        let mut openings = BTreeSet::new();
        for (i, f) in state.facts.iter().enumerate() {
            let m = &f.movement;
            let amount = entries[i].amount.minor();
            let Some(op) = &f.operation else { continue };
            let mut add = |fact: usize,
                           category: &CategoryId,
                           part: Option<PartId>,
                           income: bool,
                           gross: i64,
                           reported: i64|
             -> Result<()> {
                let kind = categories
                    .get(category)
                    .ok_or_else(|| m.error("missing_category"))?;
                if (*kind == Group::Income) != income || gross <= 0 {
                    return Err(m.error("invalid_allocation"));
                }
                if targets.insert((&m.id, part.clone()), rows.len()).is_some() {
                    return Err(m.error("duplicate_part"));
                }
                rows.push(Row {
                    fact,
                    part,
                    category: category.clone(),
                    income,
                    reversed: legacy.contains(&m.id),
                    gross: Magnitude(reported),
                    remaining: gross,
                    refunds: vec![],
                });
                Ok(())
            };
            match op {
                Operation::Income { category, parts } | Operation::Expense { category, parts } => {
                    let income = matches!(op, Operation::Income { .. });
                    if amount == 0 || (income != (amount > 0) && !legacy.contains(&m.id)) {
                        return Err(m.error("invalid_sign"));
                    }
                    let gross = amount.checked_abs().ok_or_else(|| m.error("overflow"))?;
                    let base = entries[i]
                        .reported
                        .minor()
                        .checked_abs()
                        .ok_or_else(|| m.error("overflow"))?;
                    match (category, parts.len()) {
                        (Some(c), 0) => add(i, c, None, income, gross, base)?,
                        (None, 2..) => {
                            let mut total = 0i128;
                            let mut ratio = SplitRatio::default();
                            for part in parts {
                                let value = minor(&part.amount, &m.id)?;
                                let reported = ratio.allocate(value, gross, base, &m.id)?;
                                add(
                                    i,
                                    &part.category,
                                    Some(part.id.clone()),
                                    income,
                                    value,
                                    reported,
                                )?;
                                total += i128::from(value);
                            }
                            if total != i128::from(gross) {
                                return Err(m.error("split_mismatch"));
                            }
                        }
                        _ => return Err(m.error("invalid_split")),
                    }
                }
                Operation::Transfer {
                    credit,
                    fee,
                    category,
                } => {
                    let j = *ids.get(&credit.0).ok_or_else(|| m.error("missing_leg"))?;
                    let peer = &state.facts[j];
                    if amount >= 0
                        || entries[j].amount.minor() <= 0
                        || peer.operation.is_some()
                        || entries[j].peer.is_some()
                        || m.account == peer.movement.account
                        || f.hidden != peer.hidden
                    {
                        return Err(m.error("invalid_transfer"));
                    }
                    let from_tracking = entries[i].off_budget;
                    let to_tracking = entries[j].off_budget;
                    if from_tracking != to_tracking {
                        let category = category
                            .as_ref()
                            .ok_or_else(|| m.error("missing_transfer_category"))?;
                        if fee.is_some() {
                            return Err(m.error("invalid_transfer"));
                        }
                        let budget_leg = if from_tracking { j } else { i };
                        entries[budget_leg].budget_income = from_tracking;
                        let gross = entries[budget_leg]
                            .amount
                            .minor()
                            .checked_abs()
                            .ok_or_else(|| m.error("overflow"))?;
                        let reported = entries[budget_leg]
                            .reported
                            .minor()
                            .checked_abs()
                            .ok_or_else(|| m.error("overflow"))?;
                        add(budget_leg, category, None, from_tracking, gross, reported)?;
                    } else if category.is_some() {
                        return Err(m.error("invalid_transfer_category"));
                    }
                    if let Some(part) = fee {
                        let value = minor(&part.amount, &m.id)?;
                        add(
                            i,
                            &part.category,
                            Some(part.id.clone()),
                            false,
                            value,
                            value,
                        )?;
                        entries[i].fee = value;
                    }
                    if i128::from(amount)
                        + i128::from(entries[j].amount.minor())
                        + i128::from(entries[i].fee)
                        != 0
                        && m.currency == peer.movement.currency
                        && !(manual_pairs.contains(&m.id)
                            && f.source.as_deref() != Some("transfer")
                            && peer.source.as_deref() != Some("transfer")
                            && fee.is_none())
                    {
                        return Err(m.error("transfer_mismatch"));
                    }
                    entries[i].peer = Some(j);
                    entries[j].peer = Some(i);
                }
                Operation::OpeningBalance => {
                    if !openings.insert(&m.account) {
                        return Err(m.error("duplicate_opening"));
                    }
                }
                Operation::Adjustment => (),
                Operation::Refund { .. } => (),
            }
        }
        for (i, f) in state.facts.iter().enumerate() {
            if let Some(Operation::Refund { purchase, part }) = &f.operation {
                let m = &f.movement;
                let k = *targets
                    .get(&(&purchase.0, part.clone()))
                    .ok_or_else(|| m.error("missing_target"))?;
                let row = &mut rows[k];
                if !f.hidden && state.facts[row.fact].hidden {
                    return Err(m.error("unavailable_target"));
                }
                if row.income || row.reversed {
                    return Err(m.error("invalid_target"));
                }
                if entries[i].off_budget != entries[row.fact].off_budget {
                    return Err(m.error("refund_budget_boundary"));
                }
                if m.currency != state.facts[row.fact].movement.currency {
                    return Err(m.error("currency_mismatch"));
                }
                let original = &entries[row.fact];
                let credit = &entries[i];
                row.remaining = crate::deduct(
                    row.remaining,
                    original.date,
                    credit.date,
                    credit.amount.minor(),
                    m,
                )?;
                entries[i].target = Some(row.fact);
                row.refunds.push(i);
            }
        }
        Ok(Self {
            state,
            cache: std::sync::OnceLock::new(),
            entries,
            rows,
            cells,
            categories,
        })
    }
}

fn groups<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> std::result::Result<Map<GroupId, Group>, D::Error> {
    struct Groups;
    impl<'de> serde::de::Visitor<'de> for Groups {
        type Value = Map<GroupId, Group>;
        fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
            f.write_str("unique group IDs")
        }
        fn visit_map<A: serde::de::MapAccess<'de>>(
            self,
            mut input: A,
        ) -> std::result::Result<Self::Value, A::Error> {
            let mut groups = Map::new();
            while let Some((id, group)) = input.next_entry()? {
                if groups.insert(id, group).is_some() {
                    return Err(serde::de::Error::custom("duplicate group"));
                }
            }
            Ok(groups)
        }
    }
    deserializer.deserialize_map(Groups)
}
