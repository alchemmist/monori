use super::*;
struct Window<'a> {
    book: &'a Book,
    c: &'a Context,
    date: Date,
    known: Date,
    start: Period,
    end: Period,
}
#[derive(Default)]
struct Ledger<'a> {
    balances: Map<&'a String, [i128; 2]>,
    transit: i128,
    journal: Vec<Value>,
    activity: Vec<Value>,
    trace: Vec<Value>,
    months: Map<Period, Month>,
    reports: Reports,
    timeline: crate::dashboard::Timeline,
}
impl Book {
    pub(super) fn summarize(
        &self,
        c: &Context,
        mut sheets: Option<&mut crate::workbook::Sheets>,
        dashboard: Option<&crate::dashboard::Dashboard>,
    ) -> Result<Summary> {
        let window = self.window(c)?;
        let mut ledger = Ledger {
            balances: self
                .state
                .accounts
                .iter()
                .map(|a| (&a.id.0, [0; 2]))
                .collect(),
            ..Ledger::default()
        };
        for i in 0..self.state.facts.len() {
            ledger.observe(&window, i)?;
        }
        let groups = dashboard.map(|_| {
            self.state
                .categories
                .iter()
                .map(|c| (&c.id, &c.group))
                .collect::<Map<_, _>>()
        });
        for row in &self.rows {
            if !window.accepted(row.fact) || self.entries[row.fact].off_budget {
                continue;
            }
            let p = Period::of(self.entries[row.fact].date);
            let net = ledger.net(&window, row, p);
            ledger.record(&window, row, p, net, sheets.as_deref_mut());
            if window.includes(row, p) {
                ledger.report(&window, row, p, net, groups.as_ref());
            }
        }
        ledger.finish(&window, dashboard)
    }
    fn window<'a>(&'a self, c: &'a Context) -> Result<Window<'a>> {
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
        self.validate_filters(c)?;
        Ok(Window {
            book: self,
            c,
            date,
            known,
            start,
            end,
        })
    }
    fn validate_filters(&self, c: &Context) -> Result<()> {
        if let Some(a) = &c.account
            && self.state.account(&a.0).is_none()
        {
            return Err(err("missing_account", &a.0));
        }
        if let Some(k) = &c.category
            && !self.categories.contains_key(k)
        {
            return Err(err("missing_category", &k.0));
        }
        Ok(())
    }
}
impl Window<'_> {
    fn visible(&self, i: usize) -> bool {
        let facts = &self.book.state.facts;
        let (known, date) = (self.known, self.date);
        let f = &facts[i];
        let e = &self.book.entries[i];
        e.known <= known
            && e.date <= date
            && (!f.hidden
                || matches!(
                    f.operation,
                    Some(Operation::Adjustment | Operation::OpeningBalance)
                ))
    }
    fn accepted(&self, i: usize) -> bool {
        self.visible(i)
            && !self.book.entries[i]
                .peer
                .is_some_and(|j| self.book.entries[j].known > self.known)
    }
    fn includes(&self, row: &Row, p: Period) -> bool {
        let f = &self.book.state.facts[row.fact];
        let c = self.c;
        !(p < self.start
            || p > self.end
            || c.account
                .as_ref()
                .is_some_and(|a| a.0 != f.movement.account)
            || c.category.as_ref().is_some_and(|k| k != &row.category))
    }
}
impl<'a> Ledger<'a> {
    fn observe(&mut self, w: &Window<'a>, i: usize) -> Result<()> {
        let f = &w.book.state.facts[i];
        let e = &w.book.entries[i];
        let m = &f.movement;
        if e.known > w.known || e.date > w.date {
            return Ok(());
        }
        let balance = self
            .balances
            .get_mut(&m.account)
            .ok_or_else(|| m.error("missing_account"))?;
        let n = i128::from(e.amount.minor());
        balance[0] += n;
        if !w.accepted(i) {
            return Ok(());
        }
        if e.target.is_some_and(|j| !w.accepted(j)) {
            return Err(m.error("unavailable_target"));
        }
        let period = Period::of(e.date);
        if e.budget_income {
            self.months.entry(period).or_default().income += n;
        }
        for post in w.book.postings(i)?.into_iter().flatten() {
            balance[1] += post.bank;
            Self::apply_post(w, e, period, &post, &mut self.months, &mut self.transit);
            Self::explain_post(w, i, period, post, &mut self.journal, &mut self.trace)?;
        }
        Ok(())
    }
    fn apply_post(
        w: &Window,
        e: &Entry,
        period: Period,
        post: &crate::journal::Posting,
        months: &mut Map<Period, Month>,
        transit: &mut i128,
    ) {
        match post.kind {
            Kind::Transfer => {
                *transit += post.offset();
                if !e.off_budget && e.peer.is_some_and(|j| w.book.entries[j].off_budget) {
                    months.entry(period).or_default().transfers += post.bank;
                }
            }
            Kind::OpeningBalance if !e.off_budget => {
                months.entry(period).or_default().opening += post.bank;
            }
            Kind::OpeningBalance
            | Kind::Income
            | Kind::Expense
            | Kind::Adjustment
            | Kind::Refund => (),
        }
    }
    fn explain_post(
        w: &Window,
        i: usize,
        period: Period,
        post: crate::journal::Posting,
        journal: &mut Vec<Value>,
        trace: &mut Vec<Value>,
    ) -> Result<()> {
        let facts = &w.book.state.facts;
        let m = &facts[i].movement;
        let e = &w.book.entries[i];
        let c = w.c;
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
        Ok(())
    }
    fn net(&mut self, w: &Window, row: &Row, p: Period) -> i64 {
        let facts = &w.book.state.facts;
        let f = &facts[row.fact];
        let c = w.c;
        let mut net = row.gross.get();
        for &j in &row.refunds {
            if !w.visible(j) {
                continue;
            }
            let credit = &w.book.entries[j];
            let q = Period::of(credit.date);
            net -= credit.amount.minor();
            if c.explain {
                self.trace.push(json!({
                    "rule": if p == q { "R1" } else { "R2" }, "fact": facts[j].movement.id,
                    "purchase": f.movement.id, "part": row.part,
                    "amount": credit.amount.minor().to_string(), "period": q.label(),
                    "economic": p.label(), "remaining": net.to_string()
                }));
            }
        }
        if row.reversed {
            net = -net;
        }
        net
    }
    fn record(
        &mut self,
        w: &Window,
        row: &Row,
        p: Period,
        net: i64,
        sheets: Option<&mut crate::workbook::Sheets>,
    ) {
        let f = &w.book.state.facts[row.fact];
        let c = w.c;
        if let Some(sheet) = sheets {
            sheet.record(&row.category, p, if row.income { net } else { -net });
        }
        if !row.income {
            let month = self.months.entry(p).or_default();
            *month.spent.entry(row.category.clone()).or_default() += i128::from(net);
        }
        if c.explain {
            self.trace.push(json!({
                    "rule": "A1", "fact": f.movement.id, "part": row.part,
                    "category": row.category, "period": p.label(),
                    "gross": row.gross.get().to_string(), "net": net.to_string(),"signed": if row.income{net}else{-net}.to_string(),
                    "envelope": (!row.income).then(||net.to_string())
                }));
        }
    }
    fn report(
        &mut self,
        w: &Window,
        row: &Row,
        p: Period,
        net: i64,
        groups: Option<&Map<&CategoryId, &GroupId>>,
    ) {
        let facts = &w.book.state.facts;
        let i = row.fact;
        let f = &facts[i];
        let entry = &w.book.entries[i];
        let c = w.c;
        if c.activity {
            let links = row
                .refunds
                .iter()
                .copied()
                .filter(|&j| w.visible(j))
                .map(|j| &facts[j].movement.id)
                .collect::<Vec<_>>();
            self.activity.push(json!({
                    "fact": f.movement.id, "part": row.part, "category": row.category,
                    "date": f.movement.date, "account": f.movement.account,
                    "kind": if row.income { "income" } else { "expense" },
                    "gross": row.gross.get().to_string(), "net": net.to_string(),"signed": if row.income{net}else{-net}.to_string(),
                    "refunded": (row.gross.get()-net.abs()).to_string(), "refunds": links,
                    "refundable": (!row.income && !row.reversed).then(||row.remaining.to_string()),
                    "envelope_outflow": (!row.income).then(||net.to_string())
                }));
        }
        if let Some(groups) = groups {
            self.timeline
                .record(&f.movement.date, groups[&row.category], row.income, net);
        }
        let k = usize::from(!row.income);
        self.reports.monthly.entry(p).or_default()[k] += i128::from(net);
        if groups.is_some() {
            return;
        }
        *self
            .reports
            .matrix
            .entry(row.category.clone())
            .or_default()
            .entry(p)
            .or_default() += i128::from(net);
        self.reports.stats[k].add(net, i, entry.date, &f.description);
    }
    fn finish(
        self,
        w: &Window,
        dashboard: Option<&crate::dashboard::Dashboard>,
    ) -> Result<Summary> {
        let Self {
            balances,
            months,
            journal,
            trace,
            activity,
            transit,
            reports,
            timeline,
        } = self;
        let c = w.c;
        let (start, end) = (w.start, w.end);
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
            "currency": w.book.state.currency, "ledger": {"accounts":accounts,
            "bank": money(bank)?, "clearing": money(transit)?,
            "with_clearing": money(bank+transit)?},
            "analytics": reports.output(&w.book.state,c.limit.unwrap_or(10) as usize)?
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
}
