use super::*;

pub(super) fn normalize(state: &mut State) -> Result<()> {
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
    for f in &mut state.facts {
        if let Some(Operation::Income { parts, .. } | Operation::Expense { parts, .. }) =
            &mut f.operation
        {
            parts.sort_by(|x, y| x.id.cmp(&y.id))
        }
    }
    Ok(())
}
pub(super) fn categories(state: &State) -> Result<Map<CategoryId, Group>> {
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
    Ok(categories)
}
pub(super) fn fact_ids(state: &State) -> Result<Map<&String, usize>> {
    let mut ids = Map::new();
    for (i, f) in state.facts.iter().enumerate() {
        if ids.insert(&f.movement.id, i).is_some() {
            return Err(f.movement.error("duplicate_fact"));
        }
    }
    Ok(ids)
}
pub(super) fn entries(state: &State, isolated: &BTreeSet<String>) -> Result<Vec<Entry>> {
    state
        .facts
        .iter()
        .map(|f| entry(state, f, isolated))
        .collect()
}
fn entry(state: &State, f: &Fact, isolated: &BTreeSet<String>) -> Result<Entry> {
    let m = &f.movement;
    if m.id.trim().is_empty() {
        return Err(m.error("missing_identity"));
    }

    let account = state
        .account(&m.account)
        .ok_or_else(|| m.error("missing_account"))?;
    let (date, amount) = m.validate()?;
    validate_amount(state, f, date, amount)?;
    let known = f.known.as_deref().map(day).transpose()?.unwrap_or(date);
    Ok(Entry {
        date,
        known,
        amount: Money(amount),
        off_budget: account.off_budget,
        budget_income: !account.off_budget && matches!(f.operation, Some(Operation::Income { .. })),
        peer: None,
        isolated: isolated.contains(&m.id),
        target: None,
        fee: 0,
    })
}
fn validate_amount(state: &State, f: &Fact, date: Date, amount: i64) -> Result<()> {
    let m = &f.movement;
    if date.year() <= 0 || m.date.len() != 10 {
        return Err(m.error("invalid_date"));
    }
    if amount == i64::MIN && !matches!(f.operation, None | Some(Operation::Transfer { .. })) {
        return Err(m.error("overflow"));
    }
    if m.currency != state.currency {
        return Err(m.error("currency_mismatch"));
    }
    Ok(())
}
type Targets<'a> = Map<(&'a String, Option<PartId>), usize>;
struct Allocations<'a> {
    categories: &'a Map<CategoryId, Group>,
    legacy: &'a BTreeSet<String>,
    targets: Targets<'a>,
    rows: Vec<Row>,
}
impl<'a> Allocations<'a> {
    fn add(
        &mut self,
        m: &'a Movement,
        fact: usize,
        category: &CategoryId,
        part: Option<PartId>,
        income: bool,
        gross: i64,
    ) -> Result<()> {
        let kind = self
            .categories
            .get(category)
            .ok_or_else(|| m.error("missing_category"))?;
        if (*kind == Group::Income) != income || gross <= 0 {
            return Err(m.error("invalid_allocation"));
        }
        if self
            .targets
            .insert((&m.id, part.clone()), self.rows.len())
            .is_some()
        {
            return Err(m.error("duplicate_part"));
        }
        self.rows.push(Row {
            fact,
            part,
            category: category.clone(),
            income,
            reversed: self.legacy.contains(&m.id),
            gross: Positive(gross),
            remaining: gross,
            refunds: vec![],
        });
        Ok(())
    }

    fn split(
        &mut self,
        m: &'a Movement,
        i: usize,
        op: &Operation,
        amount: i64,
        category: &Option<CategoryId>,
        parts: &[Allocation],
    ) -> Result<()> {
        let income = matches!(op, Operation::Income { .. });
        if amount == 0 || (income != (amount > 0) && !self.legacy.contains(&m.id)) {
            return Err(m.error("invalid_sign"));
        }
        let gross = amount.checked_abs().ok_or_else(|| m.error("overflow"))?;
        self.parts(m, i, income, gross, category, parts)
    }
    fn parts(
        &mut self,
        m: &'a Movement,
        i: usize,
        income: bool,
        gross: i64,
        category: &Option<CategoryId>,
        parts: &[Allocation],
    ) -> Result<()> {
        match (category, parts.len()) {
            (Some(c), 0) => self.add(m, i, c, None, income, gross)?,
            (None, 2..) => {
                let mut total = 0i128;
                for part in parts {
                    let value = minor(&part.amount, &m.id)?;
                    self.add(m, i, &part.category, Some(part.id.clone()), income, value)?;
                    total += i128::from(value);
                }
                if total != i128::from(gross) {
                    return Err(m.error("split_mismatch"));
                }
            }
            _ => return Err(m.error("invalid_split")),
        }
        Ok(())
    }
    fn transfer(
        &mut self,
        pair: Pair<'a>,
        entries: &mut [Entry],
        fee: &Option<Allocation>,
        manual_pairs: &BTreeSet<String>,
    ) -> Result<()> {
        let Pair { i, j, f, peer } = pair;
        let m = &f.movement;
        let amount = entries[i].amount.minor();
        pair.validate(entries)?;
        if let Some(part) = fee {
            let value = minor(&part.amount, &m.id)?;
            self.add(m, i, &part.category, Some(part.id.clone()), false, value)?;
            entries[i].fee = value;
        }
        if i128::from(amount) + i128::from(entries[j].amount.minor()) + i128::from(entries[i].fee)
            != 0
            && !(manual_pairs.contains(&m.id)
                && f.source.as_deref() != Some("transfer")
                && peer.source.as_deref() != Some("transfer")
                && fee.is_none())
        {
            return Err(m.error("transfer_mismatch"));
        }
        entries[i].peer = Some(j);
        entries[j].peer = Some(i);
        Ok(())
    }
}
struct Pair<'a> {
    i: usize,
    j: usize,
    f: &'a Fact,
    peer: &'a Fact,
}
impl<'a> Pair<'a> {
    fn resolve(
        state: &'a State,
        ids: &Map<&String, usize>,
        i: usize,
        credit: &FactId,
        category: &Option<CategoryId>,
    ) -> Result<Self> {
        let f = &state.facts[i];
        let m = &f.movement;
        if category.is_some() {
            return Err(m.error("invalid_transfer_category"));
        }
        let j = *ids.get(&credit.0).ok_or_else(|| m.error("missing_leg"))?;
        Ok(Self {
            i,
            j,
            f,
            peer: &state.facts[j],
        })
    }

    fn validate(&self, entries: &[Entry]) -> Result<()> {
        let j = self.j;
        let f = self.f;
        let peer = self.peer;
        let m = &f.movement;
        let amount = entries[self.i].amount.minor();
        if amount >= 0
            || entries[j].amount.minor() <= 0
            || peer.operation.is_some()
            || entries[j].peer.is_some()
            || m.account == peer.movement.account
            || f.hidden != peer.hidden
        {
            return Err(m.error("invalid_transfer"));
        }
        Ok(())
    }
}
pub(super) fn allocate(
    state: &State,
    ids: Map<&String, usize>,
    entries: &mut [Entry],
    categories: &Map<CategoryId, Group>,
    legacy: &BTreeSet<String>,
    manual_pairs: &BTreeSet<String>,
) -> Result<Vec<Row>> {
    let mut allocations = Allocations {
        categories,
        legacy,
        targets: Map::new(),
        rows: vec![],
    };
    let mut openings = BTreeSet::new();
    let operations = operations(state);
    for (i, f, op) in operations {
        let m = &f.movement;
        let amount = entries[i].amount.minor();
        allocations.apply(
            i,
            m,
            amount,
            op,
            Pairing {
                state,
                ids: &ids,
                entries,
                manual_pairs,
                openings: &mut openings,
            },
        )?;
    }
    refunds(state, entries, &allocations.targets, &mut allocations.rows)?;
    Ok(allocations.rows)
}
fn refunds(
    state: &State,
    entries: &mut [Entry],
    targets: &Targets,
    rows: &mut [Row],
) -> Result<()> {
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
    Ok(())
}

fn check_opening<'a>(openings: &mut BTreeSet<&'a String>, m: &'a Movement) -> Result<()> {
    if openings.insert(&m.account) {
        Ok(())
    } else {
        Err(m.error("duplicate_opening"))
    }
}

fn operations(state: &State) -> impl Iterator<Item = (usize, &Fact, &Operation)> {
    state
        .facts
        .iter()
        .enumerate()
        .filter_map(|(i, f)| f.operation.as_ref().map(|op| (i, f, op)))
}

struct Pairing<'a, 'b> {
    state: &'a State,
    ids: &'b Map<&'a String, usize>,
    entries: &'b mut [Entry],
    manual_pairs: &'b BTreeSet<String>,
    openings: &'b mut BTreeSet<&'a String>,
}
impl<'a> Allocations<'a> {
    fn apply(
        &mut self,
        i: usize,
        m: &'a Movement,
        amount: i64,
        op: &'a Operation,
        ctx: Pairing<'a, '_>,
    ) -> Result<()> {
        let Pairing {
            state,
            ids,
            entries,
            manual_pairs,
            openings,
        } = ctx;
        match op {
            Operation::Income { category, parts } | Operation::Expense { category, parts } => {
                self.split(m, i, op, amount, category, parts)?;
            }
            Operation::Transfer {
                credit,
                fee,
                category,
            } => {
                let pair = Pair::resolve(state, ids, i, credit, category)?;
                self.transfer(pair, entries, fee, manual_pairs)?;
            }
            Operation::OpeningBalance => {
                check_opening(openings, m)?;
            }
            Operation::Adjustment | Operation::Refund { .. } => (),
        }
        Ok(())
    }
}
