use super::*;
fn missing(id: &str) -> crate::Diagnostic {
    err("missing_fact", id)
}
impl Command {
    pub(super) fn apply(
        self,
        state: &mut State,
        ctx: &Context,
        before: &Result<Value>,
    ) -> Result<()> {
        match self {
            Command::Reconcile {
                id,
                account,
                target,
            } => {
                return reconcile(state, ctx, before, id, account, target);
            }
            Command::Opening {
                id,
                account,
                amount,
                date,
                floor,
            } => {
                let first = Period::parse(&floor)?;
                let fallback = state
                    .facts
                    .iter()
                    .filter(|f| f.movement.account == account.0)
                    .map(|f| &f.movement.date)
                    .min()
                    .cloned();
                let date = date
                    .or(fallback)
                    .map(|s| day(&s))
                    .transpose()?
                    .filter(|d| Period::of(*d) >= first)
                    .map_or_else(|| format!("{floor}-01"), |d| d.to_string());
                state.facts.push(Fact {
                    movement: Movement {
                        id: id.0,
                        amount,
                        account: account.0,
                        date,
                        currency: state.currency.clone(),
                    },
                    operation: Some(Operation::OpeningBalance),
                    known: None,
                    source: None,
                    hidden: false,
                    description: String::new(),
                });
            }
            other => return other.edit_facts(state),
        }
        Ok(())
    }
    fn edit_facts(self, state: &mut State) -> Result<()> {
        match self {
            Command::Replace(f) => {
                let item = state
                    .facts
                    .iter_mut()
                    .find(|x| x.movement.id == f.movement.id)
                    .ok_or_else(|| missing(&f.movement.id))?;
                *item = f;
            }
            Command::Delete(id) => {
                let i = state
                    .facts
                    .iter()
                    .position(|f| f.movement.id == id.0)
                    .ok_or_else(|| missing(&id.0))?;
                state.facts.remove(i);
            }
            Command::Classify { id, operation } => {
                state
                    .facts
                    .iter_mut()
                    .find(|f| f.movement.id == id.0)
                    .ok_or_else(|| missing(&id.0))?
                    .operation = operation;
            }
            Command::Visibility { id, hidden } => {
                state
                    .facts
                    .iter_mut()
                    .find(|f| f.movement.id == id.0)
                    .ok_or_else(|| missing(&id.0))?
                    .hidden = hidden;
            }
            other => return other.plan(state),
        }
        Ok(())
    }
    fn plan(self, state: &mut State) -> Result<()> {
        match self {
            Command::Insert(f) => state.facts.push(f),
            Command::Distribute {
                category,
                start,
                months,
            } => distribute(state, category, Period::parse(&start)?, months)?,
            Command::Assign(a) => {
                state
                    .assignments
                    .retain(|b| b.category != a.category || b.period != a.period);
                state.assignments.push(a);
            }
            Command::Unassign { category, period } => {
                let i = state
                    .assignments
                    .iter()
                    .position(|a| a.category == category && a.period == period)
                    .ok_or_else(|| missing(&category.0))?;
                state.assignments.remove(i);
            }
            other => return other.configure(state),
        }
        Ok(())
    }
    fn configure(self, state: &mut State) -> Result<()> {
        match self {
            Command::AddAccount(a) => state.accounts.push(a),
            Command::RemoveAccount(a) => {
                let i = state
                    .accounts
                    .iter()
                    .position(|x| x.id == a)
                    .ok_or_else(|| missing(&a.0))?;
                state.accounts.remove(i);
            }
            Command::SetCategory(c) => {
                state.categories.retain(|x| x.id != c.id);
                state.categories.push(c);
            }
            Command::RemoveCategory(id) => {
                let i = state
                    .categories
                    .iter()
                    .position(|c| c.id == id)
                    .ok_or_else(|| missing(&id.0))?;
                state.categories.remove(i);
            }
            Command::SetGroup { id, kind } => {
                state.groups.insert(id, kind);
            }
            Command::RemoveGroup(id) => {
                return state
                    .groups
                    .remove(&id)
                    .map(|_| ())
                    .ok_or_else(|| missing(&id.0));
            }
            Command::Reconcile { .. }
            | Command::Opening { .. }
            | Command::Classify { .. }
            | Command::Visibility { .. }
            | Command::Insert(_)
            | Command::Replace(_)
            | Command::Delete(_)
            | Command::Distribute { .. }
            | Command::Assign(_)
            | Command::Unassign { .. } => unreachable!("handled before configuration"),
        }
        Ok(())
    }
}
fn reconcile(
    state: &mut State,
    ctx: &Context,
    before: &Result<Value>,
    id: FactId,
    account: AccountId,
    target: String,
) -> Result<()> {
    let baseline = before.as_ref().map_err(|e| err(e.code, &e.fact))?;
    let accepted = baseline["ledger"]["accounts"][&account.0]["accepted"]
        .as_str()
        .ok_or_else(|| err("missing_account", &account.0))?;
    let delta = i128::from(minor(&target, &id.0)?) - i128::from(minor(accepted, &id.0)?);
    if delta != 0 {
        state.facts.push(Fact {
            movement: Movement {
                id: id.0,
                account: account.0,
                date: ctx.as_of.clone(),
                currency: state.currency.clone(),
                amount: money(delta)?,
            },
            operation: Some(Operation::Adjustment),
            known: Some(ctx.known_at.clone()),
            source: Some("adjustment".into()),
            hidden: true,
            description: String::new(),
        });
    }
    Ok(())
}
