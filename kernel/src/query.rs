use crate::{journal::Kind, model::*};
use serde_json::{Value, json};
use std::collections::BTreeMap as Map;
use time::Date;

#[derive(Default, Clone, serde::Serialize, serde::Deserialize)]
struct Month {
    income: i128,
    opening: i128,
    transfers: i128,
    spent: Map<CategoryId, i128>,
}
#[derive(Default)]
struct Stats {
    amounts: Vec<(i64, usize)>,
    week: [i128; 7],
    days: [i128; 31],
    merchants: Map<String, (i128, usize, String)>,
}
impl Stats {
    fn add(&mut self, amount: i64, i: usize, date: Date, description: &str) {
        if amount <= 0 {
            return;
        }
        self.amounts.push((amount, i));
        self.week[date.weekday().number_days_from_monday() as usize] += i128::from(amount);
        self.days[date.day() as usize - 1] += i128::from(amount);
        let key = merchant(description);
        let v = self
            .merchants
            .entry(if key.is_empty() {
                "(no description)".into()
            } else {
                key
            })
            .or_default();
        if v.1 == 0 {
            v.2 = description.to_string();
        }
        v.0 += i128::from(amount);
        v.1 += 1;
    }
    fn output(mut self, state: &State, limit: usize) -> Result<Value> {
        self.amounts
            .sort_unstable_by_key(|&(v, i)| (v, std::cmp::Reverse(i)));
        let largest = self.amounts.last().map(|(value, i)| {
            let f = &state.facts[*i];
            json!({
                "fact": f.movement.id, "date": f.movement.date,
                "description": f.description, "amount": value.to_string()
            })
        });
        let mut merchants = self.merchants.into_iter().collect::<Vec<_>>();
        merchants.sort_by_key(|(_, v)| std::cmp::Reverse(v.0));
        let top = merchants
            .into_iter()
            .take(limit)
            .map(|(key, (total, n,full))| Ok(json!({"name":key,"fullName":if full.is_empty(){&key}else{&full},"total":money(total)?,"count":n})))
            .collect::<Result<Vec<_>>>()?;
        Ok(json!({
            "count": self.amounts.len(),
            "median": self.amounts.get(self.amounts.len()/2).map_or(0,|x|x.0).to_string(),
            "largest": largest,
            "weekday": self.week.into_iter().map(money).collect::<Result<Vec<_>>>()?,
            "day": self.days.into_iter().map(money).collect::<Result<Vec<_>>>()?,
            "merchants": top
        }))
    }
}
pub(crate) fn ratio(n: i128, d: i128) -> Result<Value> {
    Ok(if d == 0 {
        Value::Null
    } else {
        json!([money(n)?, money(d)?])
    })
}
#[derive(Default)]
struct Reports {
    monthly: Map<Period, [i128; 2]>,
    matrix: Map<CategoryId, Map<Period, i128>>,
    stats: [Stats; 2],
}
impl Reports {
    fn output(self, s: &State, limit: usize) -> Result<Value> {
        let mut years = Map::<i32, [i128; 3]>::new();
        let mut months = Map::new();
        let (mut earned, mut spent) = (0i128, 0i128);
        for (p, [income, expense]) in &self.monthly {
            earned += income;
            spent += expense;
            let t = years.entry(p.0 / 12).or_default();
            t[0] += income;
            t[1] += expense;
            t[2] += 1;
            months.insert(
                p.label(),
                json!({
                    "income": money(*income)?, "expense": money(*expense)?,
                    "net": money(income-expense)?, "cumulative_net": money(earned-spent)?
                }),
            );
        }
        let mut annual = Map::new();
        for (y, [i, e, n]) in years {
            annual.insert(
                y,
                json!({
                    "income": money(i)?, "expense": money(e)?, "net": money(i-e)?,
                    "savings": ratio(i-e,i)?, "average_expense": ratio(e,n)?, "months": n
                }),
            );
        }
        let (categories, ranked) = self.category_series(s)?;
        let ranks = self.ranks(ranked, limit)?;
        let [income, expense] = self.stats;
        Ok(json!({
            "totals": {"income":money(earned)?, "expense": money(spent)?,
            "net": money(earned-spent)?, "savings": ratio(earned-spent,earned)?},
            "monthly": months, "annual": annual, "categories": categories,
            "income_matrix": ranks[0], "expense_matrix": ranks[1],
            "income": income.output(s,limit)?, "expense": expense.output(s,limit)?
        }))
    }
}
enum SummarySource<'a> {
    Cached(&'a Summary),
    Local(Box<Summary>),
}
impl AsRef<Summary> for SummarySource<'_> {
    fn as_ref(&self) -> &Summary {
        match self {
            Self::Cached(s) => s,
            Self::Local(s) => s,
        }
    }
}
pub(crate) enum Output<'a> {
    Full,
    Grid,
    Table(&'a mut Vec<i64>),
}
pub(crate) struct Summary {
    context: Context,
    months: Map<Period, Month>,
    start: Period,
    end: Period,
    effects: Value,
}
impl Book {
    pub fn project(&self, c: &Context) -> Result<Value> {
        self.with_assignments(c, &self.cells)
    }
    pub fn with_assignments(&self, c: &Context, cells: &Cells) -> Result<Value> {
        self.projection(c, cells, Output::Full)
    }
    pub(crate) fn projection(&self, c: &Context, cells: &Cells, output: Output) -> Result<Value> {
        let summary = self.summary_for(c)?;
        self.render_summary(summary.as_ref(), c, cells, output)
    }
    fn summary_for<'a>(&'a self, c: &Context) -> Result<SummarySource<'a>> {
        if let Some(value) = self.cache.get().filter(|v| v.context == *c) {
            return Ok(SummarySource::Cached(value));
        }
        let new = self.summarize(c, None, None)?;
        if c.journal || c.explain || c.activity || self.cache.get().is_some() {
            return Ok(SummarySource::Local(Box::new(new)));
        }
        match self.cache.set(new) {
            Ok(()) => self
                .cache
                .get()
                .map(SummarySource::Cached)
                .ok_or_else(|| err("missing_summary", "state")),
            Err(value) => Ok(SummarySource::Local(Box::new(value))),
        }
    }
    fn render_summary(
        &self,
        summary: &Summary,
        c: &Context,
        cells: &Cells,
        output: Output,
    ) -> Result<Value> {
        let mut result = if !matches!(output, Output::Full) {
            Value::Null
        } else {
            summary.effects.clone()
        };
        let trace = if c.explain {
            result["derivation"].as_array_mut()
        } else {
            None
        };
        let budget = self.budget(
            cells,
            summary.months.clone(),
            summary.start,
            summary.end,
            trace,
            output,
        )?;
        result["budget"] = budget;
        Ok(result)
    }
    fn history(account: Option<AccountId>) -> Context {
        Context {
            as_of: "9999-12-31".into(),
            known_at: "9999-12-31".into(),
            from: "0001-01".into(),
            through: None,
            account,
            category: None,
            explain: false,
            journal: false,
            activity: false,
            limit: Some(0),
        }
    }
    pub fn analytics(&self, context: &Context) -> Result<Value> {
        let mut summary = self.summarize(context, None, None)?;
        Ok(json!({"value":summary.effects["analytics"].take()}))
    }
    pub fn dashboard(&self, request: &crate::dashboard::Dashboard) -> Result<Value> {
        let mut summary =
            self.summarize(&Self::history(request.account.clone()), None, Some(request))?;
        Ok(json!({"value":summary.effects["dashboard"].take()}))
    }
    pub fn workbook(&self, mut sheets: crate::workbook::Sheets) -> Result<Value> {
        let mut summary = self.summarize(&Self::history(None), Some(&mut sheets), None)?;
        sheets.output(self, summary.effects["analytics"]["monthly"].take())
    }
}
mod budget;
mod summary;

pub(crate) fn merchant(description: &str) -> String {
    description
        .to_uppercase()
        .replace(|c: char| c.is_ascii_digit() || c == '*', " ")
        .split_whitespace()
        .take(3)
        .collect::<Vec<_>>()
        .join(" ")
}
pub(crate) fn annual(series: Map<String, [i64; 2]>) -> Result<Value> {
    let mut report = Reports::default();
    for (p, [i, e]) in series {
        report
            .monthly
            .insert(Period::parse(&p)?, [i.into(), e.into()]);
    }
    let state = State {
        currency: "RUB".into(),
        accounts: vec![],
        groups: Map::new(),
        categories: vec![],
        facts: vec![],
        assignments: vec![],
    };
    Ok(report.output(&state, 0)?["annual"].take())
}

const HEADER: &[u8] = b"MFKB\x03\x04";
const MAX_BYTES: usize = 16 << 20;
#[derive(serde::Serialize, serde::Deserialize)]
struct Packet {
    floor: Period,
    currency: String,
    groups: Map<GroupId, Group>,
    categories: Vec<Category>,
    assignments: Vec<Assignment>,
    months: Map<Period, Month>,
}

impl Packet {
    fn validate_amounts(&self) -> Result<()> {
        for m in self.months.values() {
            for &n in m
                .spent
                .values()
                .chain([&m.income, &m.opening, &m.transfers])
            {
                checked(n)?;
            }
        }
        Ok(())
    }
}

pub struct BudgetBasis {
    book: Book,
    floor: Period,
    months: Map<Period, Month>,
}
impl BudgetBasis {
    pub fn export(snapshot: &[u8], from: &str) -> std::result::Result<Vec<u8>, String> {
        let input: crate::monori::Snapshot =
            serde_json::from_slice(snapshot).map_err(|_| "invalid_snapshot")?;
        Self::encode(input, from).map_err(|e| e.code.to_string())
    }
    pub(crate) fn encode(input: crate::monori::Snapshot, from: &str) -> Result<Vec<u8>> {
        let floor = Period::parse(from)?;
        let book = input.book(floor)?;
        let months = book.summarize(&Book::history(None), None, None)?.months;
        let State {
            currency,
            groups,
            categories,
            assignments,
            ..
        } = book.state;
        let packet = Packet {
            floor,
            currency,
            groups,
            categories,
            assignments,
            months,
        };
        packet.validate_amounts()?;
        let mut bytes = HEADER.to_vec();
        bytes.extend(postcard::to_allocvec(&packet).map_err(|_| err("invalid_basis", from))?);
        if bytes.len() > MAX_BYTES {
            return Err(err("basis_too_large", from));
        }
        Ok(bytes)
    }
    pub fn load(bytes: &[u8]) -> std::result::Result<Self, String> {
        Self::decode(bytes).map_err(|e| e.code.to_string())
    }
    fn decode(bytes: &[u8]) -> Result<Self> {
        let invalid = || err("invalid_basis", "packet");
        let packet = Packet::read(bytes)?;
        let Packet {
            floor,
            currency,
            groups,
            categories,
            assignments,
            months,
        } = packet;
        let book = Book::compile(State {
            currency,
            groups,
            categories,
            assignments,
            accounts: vec![],
            facts: vec![],
        })?;
        for period in months.keys().chain([&floor]) {
            if !(12..120000).contains(&period.0) {
                return Err(invalid());
            }
        }
        for m in months.values() {
            if m.spent.keys().any(|id| !book.categories.contains_key(id)) {
                return Err(invalid());
            }
        }
        Ok(Self {
            book,
            floor,
            months,
        })
    }
    pub fn table(&self, through: &str, edits: &[i64]) -> std::result::Result<Vec<i64>, String> {
        self.render(through, edits).map_err(|e| e.code.to_string())
    }
    fn render(&self, through: &str, edits: &[i64]) -> Result<Vec<i64>> {
        let end = Period::parse(through)?;
        let count = i64::from(end.0 - self.floor.0) + 1;
        if count <= 0 || !edits.len().is_multiple_of(4) {
            return Err(err("invalid_range", through));
        }
        let mut cells = self.book.cells.clone();
        for edit in edits.as_chunks::<4>().0 {
            let id = CategoryId(edit[0].to_string());
            if !matches!(
                self.book.categories.get(&id),
                Some(Group::Expense | Group::Goal)
            ) {
                return Err(err("invalid_category", &id.0));
            }
            let period = Period::parse(&format!("{:04}-{:02}", edit[1], edit[2]))?;
            cells.insert((period, id), edit[3]);
        }
        let history = self
            .months
            .keys()
            .chain(cells.keys().map(|(p, _)| p))
            .filter(|&&p| p < self.floor)
            .collect::<std::collections::BTreeSet<_>>();
        if (count + history.len() as i64) * (self.book.categories.len() as i64 + 1) > 1_000_000 {
            return Err(err("invalid_range", through));
        }
        let mut table = vec![];
        self.book.budget(
            &cells,
            self.months.clone(),
            self.floor,
            end,
            None,
            Output::Table(&mut table),
        )?;
        Ok(table)
    }
}
impl Packet {
    fn read(bytes: &[u8]) -> Result<Self> {
        let invalid = || err("invalid_basis", "packet");
        if bytes.len() > MAX_BYTES {
            return Err(invalid());
        }
        let payload = bytes.strip_prefix(HEADER).ok_or_else(invalid)?;
        let packet: Packet = postcard::from_bytes(payload).map_err(|_| invalid())?;
        if postcard::to_allocvec(&packet).map_err(|_| invalid())? != payload {
            return Err(invalid());
        }
        packet.validate_amounts()?;
        Ok(packet)
    }
}
mod report;
