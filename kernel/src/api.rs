use crate::{Movement, model::*, query::Output};
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Request {
    version: u32,
    state: State,
    action: Action,
    #[serde(default)]
    partial: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "snake_case")]
enum Action {
    Validate,
    Project(Context),
    BudgetGrid {
        context: Context,
        budgets: Vec<crate::monori::Cell>,
    },
    Analytics(Context),
    Dashboard(crate::dashboard::Dashboard),
    Preview(Change),
    Apply(Change),
    Verify {
        context: Context,
        witness: Value,
    },
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Change {
    context: Context,
    commands: Vec<Command>,
    #[serde(default)]
    compact: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "snake_case")]
enum Command {
    Insert(Fact),
    Replace(Fact),
    Delete(FactId),
    Assign(Assignment),
    Distribute {
        category: CategoryId,
        start: String,
        months: Option<u8>,
    },
    Classify {
        id: FactId,
        operation: Option<Operation>,
    },
    Visibility {
        id: FactId,
        hidden: bool,
    },
    Opening {
        id: FactId,
        account: AccountId,
        amount: String,
        date: Option<String>,
        floor: String,
    },
    Unassign {
        category: CategoryId,
        period: String,
    },
    AddAccount(Account),
    RemoveAccount(AccountId),
    SetCategory(Category),
    RemoveCategory(CategoryId),
    SetGroup {
        id: GroupId,
        kind: Group,
    },
    RemoveGroup(GroupId),
    Reconcile {
        id: FactId,
        account: AccountId,
        target: String,
    },
}
fn response(r: Result<Value>, partial: bool) -> Value {
    let mut v = match r {
        Ok(v) => v,
        Err(e) => json!({"error":e}),
    };
    v["version"] = json!(1);
    v["kernel"] = json!(env!("CARGO_PKG_VERSION"));
    v["rules"] = json!("snapshot-4");
    if partial {
        v["status"] = json!("incomplete");
    }
    v
}
pub(crate) fn run(r: Request) -> Value {
    let partial = r.partial;
    let result = if r.version != 1 {
        Err(err("unsupported_version", "version"))
    } else if partial {
        Err(err("incomplete_snapshot", "state"))
    } else {
        Book::compile(r.state).and_then(|b| b.execute(r.action))
    };
    response(result, partial)
}
pub struct Session(Book);
impl Session {
    pub(crate) fn from_input(input: crate::monori::Input) -> std::result::Result<Self, String> {
        input
            .load()
            .map(Self)
            .map_err(|e| response(Err(e), false).to_string())
    }
    pub fn load(input: &str) -> std::result::Result<Self, String> {
        if let Ok(data) = serde_json::from_str::<crate::monori::Input>(input) {
            return Self::from_input(data);
        }
        let state = serde_json::from_str(input)
            .map_err(|_| response(Err(err("invalid_request", "state")), false).to_string())?;
        Book::compile(state)
            .map(Self)
            .map_err(|e| response(Err(e), false).to_string())
    }
    pub fn budget_table(&self, input: &str) -> std::result::Result<Vec<i64>, String> {
        let mut table = Vec::new();
        let result = match serde_json::from_str(input) {
            Ok(Action::BudgetGrid { context, budgets }) => {
                self.0.grid(&context, budgets, Output::Table(&mut table))
            }
            _ => Err(err("invalid_request", "budget_grid")),
        };
        result
            .map(|_| table)
            .map_err(|e| response(Err(e), false).to_string())
    }
    pub fn execute(&self, input: &str) -> String {
        let action = serde_json::from_str(input).map_err(|_| err("invalid_request", "action"));
        response(action.and_then(|a| self.0.execute(a)), false).to_string()
    }
}
impl Book {
    fn grid(
        &self,
        context: &Context,
        budgets: Vec<crate::monori::Cell>,
        output: Output,
    ) -> Result<Value> {
        let assignments = crate::monori::budget_assignments(budgets, |id| {
            self.categories.get(&CategoryId(id.to_string())).copied()
        });
        let cells = Self::assignments(&self.categories, &assignments)?;
        self.projection(context, &cells, output)
    }
    fn execute(&self, action: Action) -> Result<Value> {
        match action {
            Action::Validate => Ok(json!({"valid":true})),
            Action::Dashboard(request) => self.dashboard(&request),
            Action::Analytics(ctx) => self.analytics(&ctx),
            Action::BudgetGrid { context, budgets } => self.grid(&context, budgets, Output::Grid),
            Action::Project(ctx) => Ok(json!({"effects":self.project(&ctx)?})),
            Action::Verify {
                mut context,
                witness,
            } => {
                context.explain = true;
                let effects = self.project(&context)?;
                Ok(json!({"verified":effects==witness}))
            }
            Action::Preview(change) | Action::Apply(change) => self.transition(change),
        }
    }
    fn transition(&self, change: Change) -> Result<Value> {
        let reconcile = change.validate_commands()?;
        let planning = change.planning();
        let mut state = self.editable_state(planning);
        let ctx = change.context;
        let before = self.project(&ctx);
        if let Err(e) = &before
            && (!matches!(e.code, "overflow" | "unavailable_target") || reconcile)
        {
            return Err(err(e.code, &e.fact));
        }
        for command in change.commands {
            command.apply(&mut state, &ctx, &before)?;
        }
        let (after, output) = self.project_change(state, &ctx, planning, change.compact)?;
        let mut result = output;
        match before {
            Ok(value) => {
                let mut diff = vec![];
                differences(&value, &after, &mut vec![], &mut diff);
                result["diff"] = Value::Array(diff);
            }
            Err(e) => {
                result["diff"] = Value::Null;
                result["baseline_error"] = json!(e);
            }
        }
        result["effects"] = after;
        Ok(result)
    }
    fn editable_state(&self, planning: bool) -> State {
        if planning {
            State {
                currency: self.state.currency.clone(),
                accounts: vec![],
                facts: vec![],
                categories: self.state.categories.clone(),
                groups: self.state.groups.clone(),
                assignments: self.state.assignments.clone(),
            }
        } else {
            self.state.clone()
        }
    }
    fn project_change(
        &self,
        mut state: State,
        ctx: &Context,
        planning: bool,
        compact: bool,
    ) -> Result<(Value, Value)> {
        let (after, output) = if planning {
            state
                .assignments
                .sort_by(|a, b| (&a.period, &a.category).cmp(&(&b.period, &b.category)));
            let cells = Self::assignments(&self.categories, &state.assignments)?;
            let after = self.with_assignments(ctx, &cells)?;
            let out = if compact {
                json!({"assignments":state.assignments})
            } else {
                state.facts = self.state.facts.clone();
                state.accounts = self.state.accounts.clone();
                json!({"state":state})
            };
            (after, out)
        } else {
            let next = Book::compile(state)?;
            (next.project(ctx)?, json!({"state":next.state}))
        };
        Ok((after, output))
    }
}
mod commands;
impl Change {
    fn validate_commands(&self) -> Result<bool> {
        if self.commands.is_empty() {
            return Err(err("empty_command", "commands"));
        }
        let reconcile = self.commands.iter().find_map(|command| match command {
            Command::Reconcile { id, .. } => Some(id),
            _ => None,
        });
        if let Some(id) = reconcile
            && self.commands.len() != 1
        {
            return Err(err("reconcile_alone", &id.0));
        }
        Ok(reconcile.is_some())
    }
    fn planning(&self) -> bool {
        self.commands.iter().all(|c| {
            matches!(
                c,
                Command::Assign(_) | Command::Unassign { .. } | Command::Distribute { .. }
            )
        })
    }
}
fn differences(a: &Value, b: &Value, path: &mut Vec<String>, out: &mut Vec<Value>) {
    if a == b {
        return;
    }
    if let (Some(left), Some(right)) = (a.as_object(), b.as_object()) {
        for k in left
            .keys()
            .chain(right.keys().filter(|k| !left.contains_key(*k)))
        {
            path.push(k.clone());
            match (left.get(k),right.get(k)){
                (Some(before),Some(after))=>differences(before,after,path,out),
                (before,after)=>out.push(json!({"path":path,"kind":if before.is_some(){"remove"}else{"add"},"before":before,"after":after})),
            }
            path.pop();
        }
    } else {
        out.push(json!({"path":path,"kind":"replace","before":a,"after":b}));
    }
}

pub(crate) fn horizon(start: Period, deadline: &str) -> Result<i32> {
    Ok((Period::of(day(deadline)?).0 - start.0 + 1).clamp(1, 120))
}
fn distribute(
    state: &mut State,
    category: CategoryId,
    start: Period,
    months: Option<u8>,
) -> Result<()> {
    let (target, count) = distribution_window(state, &category, start, months)?;
    let mut left = i128::from(target);
    for cell in &state.assignments {
        if cell.category == category && Period::parse(&cell.period)? < start {
            left -= i128::from(minor(&cell.amount, &category.0)?);
        }
    }
    let left = left.max(0);
    let n = i128::from(count);
    let first = start.label();
    state
        .assignments
        .retain(|a| a.category != category || a.period < first);
    for i in 0..count {
        state.assignments.push(Assignment {
            category: category.clone(),
            period: Period(start.0 + i).label(),
            amount: money(left / n + i128::from(i128::from(i) < left % n))?,
        });
    }
    Ok(())
}
fn distribution_window(
    state: &State,
    category: &CategoryId,
    start: Period,
    months: Option<u8>,
) -> Result<(i64, i32)> {
    let invalid = || err("invalid_distribution", &category.0);
    let c = state
        .categories
        .iter()
        .find(|c| &c.id == category)
        .ok_or_else(invalid)?;
    let target = minor(c.goal.as_deref().ok_or_else(invalid)?, &category.0)?;
    let count = match months {
        Some(n) => i32::from(n),
        None => horizon(start, c.deadline.as_deref().ok_or_else(invalid)?)?,
    };
    if !valid_window(target, start, count) {
        return Err(invalid());
    }
    Ok((target, count))
}
fn valid_window(target: i64, start: Period, count: i32) -> bool {
    (1..=120).contains(&count) && target > 0 && start.0 + count <= 120000
}
