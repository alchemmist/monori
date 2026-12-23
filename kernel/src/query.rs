use crate::{journal::Kind, model::*};
use serde_json::{Value, json};
use std::collections::BTreeMap as Map;
use time::Date;

#[derive(Default, Clone, serde::Serialize, serde::Deserialize)]
struct Month {
    income: i128,
    opening: i128,
    late: i128,
    cash_out: Map<CategoryId, i128>,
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
        for (p, [income, expense]) in self.monthly {
            earned += income;
            spent += expense;
            let t = years.entry(p.0 / 12).or_default();
            t[0] += income;
            t[1] += expense;
            t[2] += 1;
            months.insert(
                p.label(),
                json!({
                    "income": money(income)?, "expense": money(expense)?,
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
        let mut ranked = [vec![], vec![]];
        let mut categories = Map::new();
        for (id, series) in &self.matrix {
            let total = series.values().sum::<i128>();
            let mut values = Map::new();
            let mut yearly = Map::<i32, i128>::new();
            if let (Some(first), Some(last)) = (series.keys().next(), series.keys().next_back()) {
                for t in first.0..=last.0 {
                    let p = Period(t);
                    let v = series.get(&p).copied().unwrap_or_default();
                    values.insert(p.label(), money(v)?);
                    *yearly.entry(t / 12).or_default() += v;
                }
            }
            let yearly = yearly
                .into_iter()
                .map(|(k, v)| Ok((k, money(v)?)))
                .collect::<Result<Map<_, _>>>()?;
            categories.insert(
                id.clone(),
                json!({"total":money(total)?,"months":values,"years":yearly}),
            );
            if series.values().any(|n| *n != 0) {
                let c = s
                    .categories
                    .binary_search_by(|c| c.id.cmp(id))
                    .map_err(|_| err("missing_category", &id.0))?;
                let k = usize::from(s.groups[&s.categories[c].group] != Group::Income);
                ranked[k].push((total, id.clone()));
            }
        }
        let mut ranks = vec![];
        for mut list in ranked {
            list.sort_by_key(|v| std::cmp::Reverse(v.0));
            let mut other = Map::<String, i128>::new();
            let mut top = vec![];
            for (i, (_, id)) in list.into_iter().enumerate() {
                if i < limit {
                    top.push(id);
                } else {
                    for (p, v) in &self.matrix[&id] {
                        *other.entry(p.label()).or_default() += v;
                    }
                }
            }
            let mut other_years = Map::<String, i128>::new();
            for (p, n) in &other {
                *other_years.entry(p[..4].to_owned()).or_default() += n;
            }
            let other_total = money(other.values().sum())?;
            let other_years = other_years
                .into_iter()
                .map(|(k, n)| Ok((k, money(n)?)))
                .collect::<Result<Map<_, _>>>()?;
            let other = other
                .into_iter()
                .map(|(k, v)| Ok((k, money(v)?)))
                .collect::<Result<Map<_, _>>>()?;
            ranks.push(json!({"top":top,"other":other,"years":other_years,"total":other_total}));
        }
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
        let local;
        let detail = c.journal || c.explain || c.activity;
        let summary = if let Some(value) = self.cache.get().filter(|v| v.context == *c) {
            value
        } else if !detail && self.cache.get().is_none() {
            let new = self.summarize(c, None, None)?;
            match self.cache.set(new) {
                Ok(()) => self
                    .cache
                    .get()
                    .ok_or_else(|| err("missing_summary", "state"))?,
                Err(value) => {
                    local = value;
                    &local
                }
            }
        } else {
            local = self.summarize(c, None, None)?;
            &local
        };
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
    fn history(account: Option<Account>) -> Context {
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
    fn summarize(
        &self,
        c: &Context,
        mut sheets: Option<&mut crate::workbook::Sheets>,
        dashboard: Option<&crate::dashboard::Dashboard>,
    ) -> Result<Summary> {
        let date = day(&c.as_of)?;
        let known = day(&c.known_at)?;
        let start = Period::parse(&c.from)?;
        let end = c
            .through
            .as_deref()
            .map(Period::parse)
            .transpose()?
            .unwrap_or(Period::of(date));
        if start > end {
            return Err(err("invalid_range", &c.from));
        }
        if let Some(a) = &c.account
            && self.state.accounts.binary_search(a).is_err()
        {
            return Err(err("missing_account", &a.0));
        }
        if let Some(k) = &c.category
            && !self.categories.contains_key(k)
        {
            return Err(err("missing_category", &k.0));
        }
        let facts = &self.state.facts;
        let visible = |i: usize| {
            let f = &facts[i];
            let e = &self.entries[i];
            e.known <= known
                && e.date <= date
                && (!f.hidden
                    || matches!(
                        f.operation,
                        Some(Operation::Adjustment | Operation::OpeningBalance)
                    ))
        };
        let mut balances: Map<_, _> = self
            .state
            .accounts
            .iter()
            .map(|id| (&id.0, [0i128; 2]))
            .collect();
        let mut journal = Vec::new();
        let mut activity = vec![];
        let mut trace = Vec::new();
        let mut transit = 0i128;
        let mut months = Map::<Period, Month>::new();
        for (i, f) in facts.iter().enumerate() {
            let e = &self.entries[i];
            let m = &f.movement;
            if e.known > known || e.date > date {
                continue;
            }
            let balance = balances
                .get_mut(&m.account)
                .ok_or_else(|| m.error("missing_account"))?;
            let n = i128::from(e.amount.minor());
            balance[0] += n;
            if !visible(i) {
                continue;
            }
            let period = Period::of(e.date);
            if e.peer.is_some_and(|j| self.entries[j].known > known) {
                continue;
            }
            if let Some(j) = e.target
                && (!visible(j)
                    || self.entries[j]
                        .peer
                        .is_some_and(|k| self.entries[k].known > known))
            {
                return Err(m.error("unavailable_target"));
            }
            for post in self.postings(i)?.into_iter().flatten() {
                balance[1] += post.bank;
                match post.kind {
                    Kind::Transfer => {
                        transit += post.offset();
                        if post.bank > 0
                            && !self.state.tracking_accounts.contains(&m.account)
                            && e.peer.is_some_and(|j| {
                                self.state
                                    .tracking_accounts
                                    .contains(&facts[j].movement.account)
                            })
                        {
                            months.entry(period).or_default().income += post.bank;
                        }
                    }
                    Kind::OpeningBalance if !self.state.tracking_accounts.contains(&m.account) => {
                        months.entry(period).or_default().opening += post.bank;
                    }
                    Kind::Income if !self.state.tracking_accounts.contains(&m.account) => {
                        months.entry(period).or_default().income += post.bank;
                    }
                    Kind::OpeningBalance
                    | Kind::Income
                    | Kind::Expense
                    | Kind::Adjustment
                    | Kind::Refund => (),
                }
                if c.journal {
                    journal.push(json!({
                        "fact": m.id, "operation": post.kind, "date": m.date,
                        "account": m.account, "bank": money(post.bank)?,
                        "counter": post.counter(), "offset": money(post.offset())?
                    }));
                }
                if c.explain {
                    trace.push(json!({
                        "rule": if matches!(post.kind, Kind::Transfer) { "T1" } else { "L1" },
                        "fact": m.id, "peer": e.peer.map(|j|&facts[j].movement.id),
                        "operation": post.kind, "period": period.label(),
                        "accepted": money(post.bank)?
                    }));
                }
            }
        }
        let mut reports = Reports::default();
        let mut timeline = crate::dashboard::Timeline::default();
        let groups = dashboard.map(|_| {
            self.state
                .categories
                .iter()
                .map(|c| (&c.id, &c.group))
                .collect::<Map<_, _>>()
        });
        for row in &self.rows {
            let i = row.fact;
            let entry = &self.entries[i];
            if !visible(i) || entry.peer.is_some_and(|j| self.entries[j].known > known) {
                continue;
            }
            let f = &facts[i];
            if self.state.tracking_accounts.contains(&f.movement.account) {
                continue;
            }
            let p = Period::of(entry.date);
            let mut net = row.gross.get();
            let mut envelope = row.gross.get();
            for &j in &row.refunds {
                if !visible(j) {
                    continue;
                }
                let credit = &self.entries[j];
                let q = Period::of(credit.date);
                net -= credit.amount.minor();
                if p == q {
                    envelope -= credit.amount.minor();
                } else {
                    months.entry(q).or_default().late += i128::from(credit.amount.minor());
                }
                if c.explain {
                    trace.push(json!({
                        "rule": if p == q { "R1" } else { "R2" }, "fact": facts[j].movement.id,
                        "purchase": f.movement.id, "part": row.part,
                        "amount": credit.amount.minor().to_string(), "period": q.label(),
                        "economic": p.label(), "remaining": net.to_string()
                    }));
                }
            }
            if row.reversed {
                net = -net;
                envelope = -envelope;
            }
            if let Some(sheet) = sheets.as_deref_mut() {
                sheet.record(&row.category, p, if row.income { net } else { -net });
            }
            if !row.income {
                let month = months.entry(p).or_default();
                *month.cash_out.entry(row.category.clone()).or_default() -= i128::from(envelope);
                *month.spent.entry(row.category.clone()).or_default() += i128::from(net);
            }
            if c.explain {
                trace.push(json!({
                    "rule": "A1", "fact": f.movement.id, "part": row.part,
                    "category": row.category, "period": p.label(),
                    "gross": row.gross.get().to_string(), "net": net.to_string(),"signed": if row.income{net}else{-net}.to_string(),
                    "envelope": (!row.income).then(||envelope.to_string())
                }));
            }
            if p < start
                || p > end
                || c.account
                    .as_ref()
                    .is_some_and(|a| a.0 != f.movement.account)
                || c.category.as_ref().is_some_and(|k| k != &row.category)
            {
                continue;
            }
            if c.activity {
                let links = row
                    .refunds
                    .iter()
                    .copied()
                    .filter(|&j| visible(j))
                    .map(|j| &facts[j].movement.id)
                    .collect::<Vec<_>>();
                activity.push(json!({
                    "fact": f.movement.id, "part": row.part, "category": row.category,
                    "date": f.movement.date, "account": f.movement.account,
                    "kind": if row.income { "income" } else { "expense" },
                    "gross": row.gross.get().to_string(), "net": net.to_string(),"signed": if row.income{net}else{-net}.to_string(),
                    "refunded": (row.gross.get()-net.abs()).to_string(), "refunds": links,
                    "refundable": (!row.income && !row.reversed).then(||row.remaining.to_string()),
                    "envelope_outflow": (!row.income).then(||envelope.to_string())
                }));
            }
            if let Some(groups) = &groups {
                timeline.record(&f.movement.date, groups[&row.category], row.income, net);
            }
            let k = usize::from(!row.income);
            reports.monthly.entry(p).or_default()[k] += i128::from(net);
            if dashboard.is_some() {
                continue;
            }
            *reports
                .matrix
                .entry(row.category.clone())
                .or_default()
                .entry(p)
                .or_default() += i128::from(net);
            reports.stats[k].add(net, i, entry.date, &f.description);
        }
        let mut accounts = Map::new();
        let mut bank = 0;
        for (a, [observed, accepted]) in balances {
            bank += accepted;
            accounts.insert(
                a,
                json!({"observed":money(observed)?,"accepted":money(accepted)?}),
            );
        }
        let charts = dashboard
            .map(|request| timeline.output(request, &reports.monthly))
            .transpose()?;
        let mut result = json!({
            "currency": self.state.currency, "ledger": {"accounts":accounts,
            "bank": money(bank)?, "clearing": money(transit)?,
            "with_clearing": money(bank+transit)?},
            "analytics": reports.output(&self.state,c.limit.unwrap_or(10) as usize)?
        });
        if let Some(charts) = charts {
            result["dashboard"] = charts;
        }
        if c.activity {
            result["activity"] = json!(activity);
        }
        if c.journal {
            result["journal"] = json!(journal);
        }
        if c.explain {
            result["derivation"] = json!(trace);
        }
        Ok(Summary {
            context: c.clone(),
            months,
            start,
            end,
            effects: result,
        })
    }
    fn budget(
        &self,
        assignments: &Cells,
        mut months: Map<Period, Month>,
        start: Period,
        end: Period,
        mut trace: Option<&mut Vec<Value>>,
        mut output: Output,
    ) -> Result<Value> {
        if let Output::Table(table) = &mut output {
            let categories = self
                .state
                .categories
                .iter()
                .filter(|c| self.categories[&c.id] != Group::Income);
            let groups: std::collections::BTreeSet<_> =
                categories.clone().map(|c| &c.group).collect();
            table.extend([1, categories.clone().count() as i64, groups.len() as i64]);
            for id in categories
                .map(|c| &c.id.0)
                .chain(groups.iter().map(|g| &g.0))
            {
                table.push(minor(id, id)?);
            }
        }
        for (p, _) in assignments.keys() {
            months.entry(*p).or_default();
        }
        let first = months.keys().next().copied().unwrap_or(start).min(start);
        let mut carry = Map::<CategoryId, [i128; 2]>::new();
        let (mut available, mut cash_deficit) = (0i128, 0i128);
        let mut history = Map::new();
        let (mut hits, mut active) = (0i64, 0i64);
        let mut overruns = Map::<_, i128>::new();
        let history_months = months.range(..start).map(|(p, _)| *p).collect::<Vec<_>>();
        let dense_start = if trace.is_some() { first } else { start };
        let historical = history_months.into_iter().filter(|p| *p < dense_start);
        let mut previous_period = first;
        for p in historical.chain((dense_start.0..=end.0).map(Period)) {
            if p.0 > previous_period.0 + 1 {
                available += cash_deficit;
                money(available)?;
                cash_deficit = 0;
            }
            previous_period = p;
            let m = months.remove(&p).unwrap_or_default();
            let previous = available;
            let debt = cash_deficit;
            cash_deficit = 0;
            let mut overspent = 0i128;
            let mut assigned = 0i128;
            let mut cells = Map::new();
            let mut groups = Map::<_, [i128; 3]>::new();
            for cat in &self.state.categories {
                let id = &cat.id;
                let kind = self.categories[id];
                if kind == Group::Income {
                    continue;
                }
                let [cash_balance, funded] = carry.entry(id.clone()).or_default();
                let allocation = i128::from(
                    assignments
                        .get(&(p, id.clone()))
                        .copied()
                        .unwrap_or_default(),
                );
                assigned += allocation;
                *funded += allocation;
                let cash_out = m.cash_out.get(id).copied().unwrap_or_default();
                let spent = m.spent.get(id).copied().unwrap_or_default();
                let out = -spent;
                let carried = (*cash_balance).max(0);
                let funds = carried + allocation;
                // Only cash left at month end can carry. Later credits restate the plan, not cash.
                *cash_balance = funds + cash_out;
                let balance = funds + out;
                if kind == Group::Expense {
                    cash_deficit += (*cash_balance).min(0);
                    overspent += balance.min(0);
                }
                checked(*cash_balance)?;
                checked(balance)?;
                if let Some(v) = trace.as_deref_mut()
                    && (carried != 0 || allocation != 0 || cash_out != 0)
                {
                    v.push(json!({
                        "rule": "B2", "period": p.label(), "category": id,
                        "carry": money(carried)?, "assigned": money(allocation)?,
                        "outflow": money(out)?, "cash_balance": money(*cash_balance)?, "balance": money(balance)?,
                        "funded": cat.goal.as_ref().map(|_|money(*funded)).transpose()?
                    }));
                }
                if p < start {
                    continue;
                }
                let group = groups.entry(&cat.group).or_default();
                group[0] += allocation;
                group[1] += out;
                group[2] += balance.max(0);
                let over = (spent - funds.max(0)).max(0);
                if funds > 0 || spent > 0 {
                    active += 1;
                    hits += i64::from(over == 0);
                    if over > 0 {
                        *overruns.entry(id).or_default() += over;
                    }
                }
                if let Output::Table(table) = &mut output {
                    checked(cash_out)?;
                    checked(funds)?;
                    checked(over)?;
                    if cat.goal.is_some() {
                        checked(*funded)?;
                    }
                    table.extend([
                        checked(allocation)?,
                        checked(out)?,
                        checked(balance)?,
                        checked(spent)?,
                    ]);
                    continue;
                }
                let mut cell = json!({
                    "assigned": money(allocation)?, "outflow": money(out)?,
                    "balance": money(balance)?, "spent": money(spent)?
                });
                let cash = money(cash_out)?;
                let available_funds = money(funds)?;
                let overrun = money(over)?;
                if matches!(output, Output::Full) {
                    cell["cash_outflow"] = cash.into();
                    cell["cash_balance"] = money(*cash_balance)?.into();
                    cell["funds"] = available_funds.into();
                    cell["overrun"] = overrun.into();
                    cell["unfunded"] = (funds <= 0 && spent > 0).into();
                    cell["ratio"] = ratio(spent, funds.max(0))?;
                }
                if let Some(target) = &cat.goal {
                    let n = i128::from(minor(target, &id.0)?);
                    let percent = if n == 0 {
                        0
                    } else {
                        ((*funded).clamp(0, n) * 100 + n / 2) / n
                    };
                    let status = if cat.archived {
                        "archived"
                    } else if n > 0 && *funded >= n {
                        "achieved"
                    } else {
                        "active"
                    };
                    cell["goal"] = json!({
                        "funded": money(*funded)?, "target": target,
                        "deadline": cat.deadline, "percent": percent as u8,
                        "status": status
                    });
                }
                cells.insert(id, cell);
            }
            available += debt + m.income + m.opening + m.late - assigned;
            checked(available)?;
            checked(cash_deficit)?;
            if let Some(v) = trace.as_deref_mut() {
                v.push(json!({
                    "rule": "B1", "period": p.label(), "previous": money(previous)?,
                    "debt": money(debt)?, "income": money(m.income)?,"inflow":money(m.income+m.opening)?,
                    "opening": money(m.opening)?, "late": money(m.late)?,
                    "assigned": money(assigned)?, "available": money(available)?
                }));
            }
            if p >= start {
                if let Output::Table(table) = &mut output {
                    for [a, o, b] in groups.values() {
                        table.extend([checked(*a)?, checked(*o)?, checked(*b)?]);
                    }
                    checked(m.income)?;
                    checked(m.opening)?;
                    table.extend([
                        checked(m.income + m.opening)?,
                        checked(m.late)?,
                        checked(available)?,
                        checked(assigned)?,
                        checked(cash_deficit)?,
                        checked(overspent)?,
                    ]);
                    continue;
                }
                let groups = groups
                    .into_iter()
                    .map(|(id, [a, o, b])| {
                        Ok((
                            id,
                            json!({"assigned":money(a)?,"outflow":money(o)?,"positive":money(b)?}),
                        ))
                    })
                    .collect::<Result<Map<_, _>>>()?;
                history.insert(
                    p.label(),
                    json!({
                        "available": money(available)?, "cash_deficit": money(cash_deficit)?, "overspent": money(overspent)?,
                        "assigned": money(assigned)?, "income": money(m.income)?,"inflow":money(m.income+m.opening)?,
                        "opening": money(m.opening)?, "refunds": money(m.late)?,
                        "categories": cells, "groups": groups
                    }),
                );
            }
        }
        let worst = overruns
            .iter()
            .max_by_key(|(_, n)| *n)
            .map(|(id, n)| json!({"category":id,"overrun":n.to_string()}));
        Ok(json!({
            "months": history, "discipline": {"hits":hits, "active": active,
            "worst": worst, "overrun": money(overruns.values().sum())?}
        }))
    }
}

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
        tracking_accounts: Default::default(),
        groups: Map::new(),
        categories: vec![],
        facts: vec![],
        assignments: vec![],
    };
    Ok(report.output(&state, 0)?["annual"].take())
}

const HEADER: &[u8] = b"MFKB\x01\x02";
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
                .cash_out
                .values()
                .chain(m.spent.values())
                .chain([&m.income, &m.opening, &m.late])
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
        if bytes.len() > MAX_BYTES {
            return Err(invalid());
        }
        let payload = bytes.strip_prefix(HEADER).ok_or_else(invalid)?;
        let packet: Packet = postcard::from_bytes(payload).map_err(|_| invalid())?;
        if postcard::to_allocvec(&packet).map_err(|_| invalid())? != payload {
            return Err(invalid());
        }
        packet.validate_amounts()?;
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
            tracking_accounts: Default::default(),
            facts: vec![],
        })?;
        for period in months.keys().chain([&floor]) {
            if !(12..120000).contains(&period.0) {
                return Err(invalid());
            }
        }
        for m in months.values() {
            if m.cash_out.keys().ne(m.spent.keys())
                || m.spent.keys().any(|id| !book.categories.contains_key(id))
            {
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
