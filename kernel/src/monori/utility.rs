fn affects_balance(t: &Transaction) -> bool {
    let adjustment = t.source.as_deref() == Some("adjustment");
    adjustment
        || !t.hidden
            && (t.category_id.is_some()
                || t.has_parts
                || !t.splits.is_empty()
                || t.transfer_id.is_some()
                || t.source.as_deref() == Some("transfer"))
}
use super::*;
fn workbook(snapshot: Snapshot) -> Result<Value> {
    let mut sheets = crate::workbook::Sheets::default();
    for b in &snapshot.budgets {
        sheets.assign(
            b.category_id,
            Period::parse(&format!("{:04}-{:02}", b.year, b.month))?,
            b.amount,
        );
    }
    snapshot.book(Period::parse("0001-01")?)?.workbook(sheets)
}

fn balances(snapshot: Snapshot, actual: Map<i64, i64>) -> Result<Value> {
    snapshot.require_complete()?;
    let mut balances: Map<_, _> = snapshot
        .accounts
        .into_iter()
        .map(|a| (a.id, i128::from(a.opening_balance.unwrap_or_default())))
        .collect();
    for t in snapshot.transactions {
        if affects_balance(&t)
            && let Some(balance) = balances.get_mut(&t.account_id)
        {
            *balance += i128::from(t.amount);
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

fn discipline(rows: Vec<PlanRow>, through: usize) -> Result<Value> {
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

fn reserve(purchases: Vec<(i64, i64, Vec<i64>)>, requests: Vec<(i64, Vec<i64>)>) -> Result<Value> {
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

fn eligible(
    credit: i64,
    purchases: Vec<(i64, Option<String>, i64)>,
    linked: Vec<(i64, Option<String>, i64)>,
) -> Result<Value> {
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

fn decimal(raw: String) -> Result<Value> {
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

fn valid_shares(parts: &[i64]) -> bool {
    parts.len() >= 2 && parts.iter().all(|&n| n > 0)
}
fn allocation(
    mut parts: Vec<i64>,
    boundary: Option<(usize, i64)>,
    shift: Option<i64>,
) -> Result<Value> {
    let invalid = || err("invalid_split", "allocation");
    if !valid_shares(&parts) || (boundary.is_some() && shift.is_some()) {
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
    let delta = requested.clamp(1 - i128::from(parts[left]), i128::from(parts[right]) - 1);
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

fn even(total: i64, count: u16) -> Result<Value> {
    if count == 0 {
        return Ok(json!([]));
    }
    let gross = i128::from(total).abs();
    let base = gross / i128::from(count);
    let mut values = vec![money(base)?; usize::from(count)];
    values[usize::from(count - 1)] = money(gross - base * i128::from(count - 1))?;
    Ok(json!(values))
}

fn combine(cells: Vec<(i32, u8, i64)>) -> Result<Value> {
    let mut sums = Map::new();
    for (year, month, amount) in cells {
        let key = Period::parse(&format!("{year:04}-{month:02}"))?.label();
        *sums.entry(key).or_default() += i128::from(amount);
    }
    amounts(sums)
}

fn split(total: i64, parts: Vec<i64>, magnitudes: bool) -> Result<Value> {
    let mut remainder = i128::from(total).abs();
    let mut signed = vec![];
    let mut valid = parts.len() >= 2 && total != 0;
    for part in parts {
        let magnitude = i128::from(part).abs();
        remainder -= magnitude;
        signed.push(money(magnitude * i128::from(total.signum()))?);
        valid &= part != 0 && (magnitudes || part.signum() == total.signum());
    }
    Ok(json!({"signed":signed,"remainder":money(remainder)?,"valid":valid&&remainder==0}))
}

fn openings(snapshot: Snapshot, floor: String) -> Result<Value> {
    snapshot.require_complete()?;
    let first = snapshot.earliest();
    let mut sums = Map::<String, i128>::new();
    let p = Period::parse(&floor)?;
    for a in &snapshot.accounts {
        if a.off_budget {
            continue;
        }
        if let Some(v) = a.opening_balance.filter(|n| *n != 0) {
            let period = opening(a, first.get(&a.id).copied(), p);
            *sums
                .entry(format!("{}-{}", period.0 / 12, period.0 % 12 + 1))
                .or_default() += i128::from(v);
        }
    }
    amounts(sums)
}

fn activity(snapshot: Snapshot) -> Result<Value> {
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
        let mut add = |category: i64, n: i64| {
            let key = if t
                .refund_of_id
                .is_some_and(|i| dates.get(&i) != Some(&t.date.get(..7)))
            {
                format!("refund-{ym}")
            } else {
                format!("{ym}-{category}")
            };
            *sums.entry(key).or_default() += i128::from(n);
        };
        if t.splits.is_empty() {
            if let Some(c) = t.category_id {
                add(c, t.amount);
            }
        } else {
            for part in &t.splits {
                add(part.category_id, part.amount);
            }
        }
    }
    amounts(sums)
}

fn horizon(start: String, deadline: String) -> Result<Value> {
    Ok(json!(crate::api::horizon(
        Period::parse(&start)?,
        &deadline
    )?))
}
fn reshape(source: i64, recipient: i64, next: i64) -> Result<Value> {
    Ok(json!(money(
        i128::from(source) + i128::from(recipient) - i128::from(next)
    )?))
}
fn refund_keys(descriptions: Vec<String>) -> Result<Value> {
    Ok(json!(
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
    ))
}
impl Utility {
    pub fn run(self) -> Result<Value> {
        match self {
            Self::Allocation {
                parts,
                boundary,
                shift,
            } => allocation(parts, boundary, shift),
            Self::Even { total, count } => even(total, count),
            Self::Reshape {
                source,
                recipient,
                next,
            } => reshape(source, recipient, next),
            Self::Combine(cells) => combine(cells),
            Self::Split {
                total,
                parts,
                magnitudes,
            } => split(total, parts, magnitudes),
            Self::Decimal(raw) => decimal(raw),
            other => other.report(),
        }
    }
    fn report(self) -> Result<Value> {
        match self {
            Self::Workbook(snapshot) => workbook(snapshot),
            Self::Balances { snapshot, actual } => balances(snapshot, actual),
            Self::Discipline { rows, through } => discipline(rows, through),
            Self::Openings { snapshot, floor } => openings(snapshot, floor),
            Self::Activity(snapshot) => activity(snapshot),
            Self::Annual(series) => crate::query::annual(series),
            other => other.lookup(),
        }
    }
    fn lookup(self) -> Result<Value> {
        match self {
            Self::Horizon { start, deadline } => horizon(start, deadline),
            Self::Reserve {
                purchases,
                requests,
            } => reserve(purchases, requests),
            Self::Eligible {
                credit,
                purchases,
                linked,
            } => eligible(credit, purchases, linked),
            Self::RefundKeys(descriptions) => refund_keys(descriptions),
            Self::Merchant(description) => Ok(json!(crate::query::merchant(&description))),
            Self::Allocation { .. }
            | Self::Reshape { .. }
            | Self::Split { .. }
            | Self::Even { .. }
            | Self::Combine(_)
            | Self::Decimal(_)
            | Self::Activity(_)
            | Self::Workbook(_)
            | Self::Discipline { .. }
            | Self::Balances { .. }
            | Self::Openings { .. }
            | Self::Annual(_) => unreachable!("handled by run or report"),
        }
    }
}
