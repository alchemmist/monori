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
pub(crate) struct Positive(i64);
impl Positive {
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
    pub gross: Positive,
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
        import::normalize(&mut state)?;
        let categories = import::categories(&state)?;
        let cells = Self::assignments(&categories, &state.assignments)?;
        let ids = import::fact_ids(&state)?;
        let mut entries = import::entries(&state, isolated)?;
        let rows = import::allocate(&state, ids, &mut entries, &categories, legacy, manual_pairs)?;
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
mod import;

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
