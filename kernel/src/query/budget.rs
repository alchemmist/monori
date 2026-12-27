use super::*;
impl Book {
    pub(super) fn budget(
        &self,
        assignments: &Cells,
        mut months: Map<Period, Month>,
        start: Period,
        end: Period,
        mut trace: Option<&mut Vec<Value>>,
        mut output: Output,
    ) -> Result<Value> {
        self.table_header(&mut output)?;
        for (p, _) in assignments.keys() {
            months.entry(*p).or_default();
        }
        let first = months.keys().next().copied().unwrap_or(start).min(start);
        let mut budget = Budget::default();
        let history_months = months.range(..start).map(|(p, _)| *p).collect::<Vec<_>>();
        let dense_start = if trace.is_some() { first } else { start };
        let historical = history_months.into_iter().filter(|p| *p < dense_start);
        let mut previous_period = first;
        for p in historical.chain((dense_start.0..=end.0).map(Period)) {
            budget.advance(p, previous_period)?;
            previous_period = p;
            let m = months.remove(&p).unwrap_or_default();
            let current = budget.categories(
                self,
                assignments,
                &m,
                p,
                start,
                &mut Render {
                    trace: trace.as_deref_mut(),
                    output: &mut output,
                },
            )?;
            budget.close(p, &m, &current, trace.as_deref_mut())?;
            if p >= start {
                budget.publish(p, &m, current, &mut output)?;
            }
        }
        budget.result()
    }
    fn table_header(&self, output: &mut Output) -> Result<()> {
        if let Output::Table(table) = output {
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
        Ok(())
    }
}
#[derive(Default)]
struct Budget<'a> {
    carry: Map<CategoryId, [i128; 2]>,
    available: i128,
    cash_deficit: i128,
    history: Map<String, Value>,
    hits: i64,
    active: i64,
    overruns: Map<&'a CategoryId, i128>,
}
#[derive(Default)]
struct PeriodBudget<'a> {
    assigned: i128,
    deficit: i128,
    cells: Map<&'a CategoryId, Value>,
    groups: Map<&'a GroupId, [i128; 3]>,
}
struct Cell<'a> {
    cat: &'a Category,
    allocation: i128,
    funded: i128,
    spent: i128,
    out: i128,
    carried: i128,
    funds: i128,
    balance: i128,
    over: i128,
}
impl<'a> Budget<'a> {
    fn advance(&mut self, p: Period, previous_period: Period) -> Result<()> {
        if p.0 > previous_period.0 + 1 {
            self.available += self.cash_deficit;
            money(self.available)?;
            self.cash_deficit = 0;
        }
        Ok(())
    }
    fn allocate(
        &mut self,
        cat: &'a Category,
        kind: Group,
        p: Period,
        m: &Month,
        assignments: &Cells,
        current: &mut PeriodBudget,
    ) -> Result<Cell<'a>> {
        let id = &cat.id;
        let [cash_balance, funded] = self.carry.entry(id.clone()).or_default();
        let allocation = i128::from(
            assignments
                .get(&(p, id.clone()))
                .copied()
                .unwrap_or_default(),
        );
        current.assigned += allocation;
        *funded += allocation;
        let spent = m.spent.get(id).copied().unwrap_or_default();
        let out = -spent;
        let carried = (*cash_balance).max(0);
        let funds = carried + allocation;
        let balance = funds + out;
        *cash_balance = balance;
        if kind == Group::Expense {
            current.deficit += (*cash_balance).min(0);
        }
        checked(balance)?;
        let over = (spent - funds.max(0)).max(0);
        Ok(Cell {
            cat,
            allocation,
            funded: *funded,
            spent,
            out,
            carried,
            funds,
            balance,
            over,
        })
    }
    fn discipline(&mut self, cell: &Cell<'a>) {
        let Cell {
            spent,
            funds,
            over,
            cat,
            ..
        } = *cell;
        let id = &cat.id;
        if funds > 0 || spent > 0 {
            self.active += 1;
            self.hits += i64::from(over == 0);
            if over > 0 {
                *self.overruns.entry(id).or_default() += over;
            }
        }
    }
    fn close(
        &mut self,
        p: Period,
        m: &Month,
        current: &PeriodBudget,
        trace: Option<&mut Vec<Value>>,
    ) -> Result<()> {
        let previous = self.available;
        let debt = self.cash_deficit;
        self.cash_deficit = current.deficit;
        let assigned = current.assigned;
        self.available += debt + m.income + m.opening + m.transfers - assigned;
        checked(self.available)?;
        checked(self.cash_deficit)?;
        if let Some(v) = trace {
            v.push(json!({
                    "rule": "B1", "period": p.label(), "previous": money(previous)?,
                    "debt": money(debt)?, "income": money(m.income)?,"inflow":money(m.income+m.opening)?,
                    "opening": money(m.opening)?, "transfers": money(m.transfers)?, "late": "0",
                    "assigned": money(assigned)?, "available": money(self.available)?
                }));
        }
        Ok(())
    }
    fn publish(
        &mut self,
        p: Period,
        m: &Month,
        current: PeriodBudget,
        output: &mut Output,
    ) -> Result<()> {
        let Self {
            available,
            cash_deficit,
            ..
        } = *self;
        if let Output::Table(table) = output {
            return current.table(table, m, available, cash_deficit);
        }
        let PeriodBudget {
            groups,
            assigned,
            cells,
            ..
        } = current;
        let groups = groups
            .into_iter()
            .map(|(id, [a, o, b])| {
                Ok((
                    id,
                    json!({"assigned":money(a)?,"outflow":money(o)?,"positive":money(b)?}),
                ))
            })
            .collect::<Result<Map<_, _>>>()?;
        self.history.insert(
                    p.label(),
                    json!({
                        "available": money(available)?, "cash_deficit": money(cash_deficit)?, "overspent": money(cash_deficit)?,
                        "assigned": money(assigned)?, "income": money(m.income)?,"inflow":money(m.income+m.opening)?,
                        "opening": money(m.opening)?, "refunds": "0",
                        "categories": cells, "groups": groups
                    }),
                );
        Ok(())
    }
    fn result(self) -> Result<Value> {
        let Self {
            overruns,
            hits,
            active,
            history,
            ..
        } = self;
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
impl<'a> PeriodBudget<'a> {
    fn record(&mut self, value: &Cell<'a>, output: &mut Output) -> Result<()> {
        let Cell {
            cat,
            allocation,
            out,
            balance,
            ..
        } = *value;
        let group = self.groups.entry(&cat.group).or_default();
        group[0] += allocation;
        group[1] += out;
        group[2] += balance.max(0);
        if let Output::Table(table) = output {
            return value.table(table);
        }
        self.cells
            .insert(&cat.id, value.json(matches!(output, Output::Full))?);
        Ok(())
    }
    fn table(
        &self,
        table: &mut Vec<i64>,
        m: &Month,
        available: i128,
        cash_deficit: i128,
    ) -> Result<()> {
        let assigned = self.assigned;
        for [a, o, b] in self.groups.values() {
            for value in [*a, *o, *b] {
                table.push(checked(value)?);
            }
        }
        checked(m.income)?;
        checked(m.opening)?;
        let deficit = checked(cash_deficit)?;
        table.extend([
            checked(m.income + m.opening)?,
            0,
            checked(available)?,
            checked(assigned)?,
            deficit,
            deficit,
        ]);
        Ok(())
    }
}
impl Cell<'_> {
    fn explain(&self, p: Period, trace: Option<&mut Vec<Value>>) -> Result<()> {
        let Self {
            cat,
            carried,
            allocation,
            out,
            balance,
            funded,
            ..
        } = *self;
        let id = &cat.id;
        if let Some(v) = trace
            && (carried != 0 || allocation != 0 || out != 0)
        {
            v.push(json!({
                "rule": "B2", "period": p.label(), "category": id,
                "carry": money(carried)?, "assigned": money(allocation)?,
                "outflow": money(out)?, "cash_balance": money(balance)?, "balance": money(balance)?,
                "funded": cat.goal.as_ref().map(|_|money(funded)).transpose()?
            }));
        }
        Ok(())
    }
    fn table(&self, table: &mut Vec<i64>) -> Result<()> {
        let Self {
            cat,
            funds,
            over,
            funded,
            allocation,
            out,
            balance,
            spent,
            ..
        } = *self;
        checked(funds)?;
        checked(over)?;
        if cat.goal.is_some() {
            checked(funded)?;
        }
        table.extend([
            checked(allocation)?,
            checked(out)?,
            checked(balance)?,
            checked(spent)?,
        ]);
        Ok(())
    }
    fn json(&self, full: bool) -> Result<Value> {
        let Self {
            allocation,
            out,
            balance,
            spent,
            funds,
            over,
            ..
        } = *self;
        let mut cell = json!({
            "assigned": money(allocation)?, "outflow": money(out)?,
            "balance": money(balance)?, "spent": money(spent)?
        });

        let available_funds = money(funds)?;
        let overrun = money(over)?;
        if full {
            cell["cash_outflow"] = cell["outflow"].clone();
            cell["cash_balance"] = cell["balance"].clone();
            cell["funds"] = available_funds.into();
            cell["overrun"] = overrun.into();
            cell["unfunded"] = (funds <= 0 && spent > 0).into();
            cell["ratio"] = ratio(spent, funds.max(0))?;
        }
        self.goal(&mut cell)?;
        Ok(cell)
    }
    fn goal(&self, cell: &mut Value) -> Result<()> {
        let Self { cat, funded, .. } = *self;
        let id = &cat.id;
        if let Some(target) = &cat.goal {
            let n = i128::from(minor(target, &id.0)?);
            let percent = if n == 0 {
                0
            } else {
                ((funded).clamp(0, n) * 100 + n / 2) / n
            };
            let status = if cat.archived {
                "archived"
            } else if n > 0 && funded >= n {
                "achieved"
            } else {
                "active"
            };
            cell["goal"] = json!({
                "funded": money(funded)?, "target": target,
                "deadline": cat.deadline, "percent": percent as u8,
                "status": status
            });
        }
        Ok(())
    }
}

struct Render<'a, 'b> {
    trace: Option<&'a mut Vec<Value>>,
    output: &'a mut Output<'b>,
}
impl<'a> Budget<'a> {
    fn categories(
        &mut self,
        book: &'a Book,
        assignments: &Cells,
        m: &Month,
        p: Period,
        start: Period,
        render: &mut Render,
    ) -> Result<PeriodBudget<'a>> {
        let mut current = PeriodBudget::default();
        for cat in &book.state.categories {
            let kind = book.categories[&cat.id];
            if kind == Group::Income {
                continue;
            }
            let cell = self.allocate(cat, kind, p, m, assignments, &mut current)?;
            cell.explain(p, render.trace.as_deref_mut())?;
            if p >= start {
                self.discipline(&cell);
                current.record(&cell, render.output)?;
            }
        }
        Ok(current)
    }
}
