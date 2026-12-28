use super::*;
#[derive(Default)]
struct Links {
    pairs: Map<i64, i64>,
    linked: BTreeSet<i64>,
    isolated: BTreeSet<String>,
    legacy: BTreeSet<String>,
    accepted: BTreeSet<i64>,
}
impl Snapshot {
    fn links(&self) -> Result<Links> {
        let mut pairs = Map::new();
        let mut linked = BTreeSet::new();
        for pair in &self.transfers {
            if pairs.insert(pair.out_tx_id, pair.in_tx_id).is_some() {
                return Err(err("duplicate_transfer", &pair.out_tx_id.to_string()));
            }
            if !linked.insert(pair.in_tx_id) {
                return Err(err("duplicate_transfer", &pair.in_tx_id.to_string()));
            }
        }
        Ok(Links {
            pairs,
            linked,
            ..Links::default()
        })
    }
    fn opening_facts(
        &self,
        floor: Period,
        currency: &String,
    ) -> Result<(Map<i64, Account>, Vec<Fact>)> {
        let mut accounts = Map::new();
        let mut facts = Vec::new();
        let first = self.earliest();
        for a in &self.accounts {
            let id = a.id.to_string();
            let account = Account {
                id: AccountId(id.clone()),
                off_budget: a.off_budget,
            };
            if accounts.insert(a.id, account).is_some() {
                return Err(err("duplicate_account", &id));
            }
            if a.currency.as_ref().is_some_and(|s| s != currency) {
                return Err(err("currency_mismatch", &id));
            }
            if let Some(amount) = a.opening_balance.filter(|n| *n != 0) {
                let p = opening(a, first.get(&a.id).copied(), floor);
                facts.push(Fact {
                    movement: Movement {
                        id: format!("opening:{id}"),
                        account: id,
                        date: format!("{}-01", p.label()),
                        currency: currency.clone(),
                        amount: amount.to_string(),
                    },
                    known: None,
                    source: None,
                    hidden: false,
                    description: String::new(),
                    operation: Some(Operation::OpeningBalance),
                });
            }
        }
        Ok((accounts, facts))
    }
    pub fn book(self, floor: Period) -> Result<Book> {
        self.require_complete()?;
        let mut links = self.links()?;
        let currency = self
            .accounts
            .iter()
            .find_map(|a| a.currency.clone())
            .unwrap_or_else(|| "RUB".into());
        let (mut accounts, mut facts) = self.opening_facts(floor, &currency)?;
        let groups: Map<_, _> = self
            .groups
            .into_iter()
            .map(|g| (GroupId(g.id.to_string()), g.kind))
            .collect();
        let mut kinds = Map::new();
        let mut categories = vec![];
        for c in self.categories {
            let id = CategoryId(c.id.to_string());
            let group = GroupId(c.group_id.to_string());
            let kind = *groups
                .get(&group)
                .ok_or_else(|| err("missing_group", &id.0))?;
            kinds.insert(c.id, kind);
            categories.push(Category {
                id,
                group,
                goal: c
                    .goal_target
                    .or((kind == Group::Goal).then_some(0))
                    .map(|n| n.to_string()),
                archived: c.archived,
                deadline: c.goal_target_date.filter(|v| !v.is_empty()),
            });
        }
        let assignments = budget_assignments(self.budgets, |id| kinds.get(&id).copied());
        let manual_pairs = self
            .transfers
            .iter()
            .filter(|pair| pair.origin.as_deref() == Some("manual"))
            .map(|pair| pair.out_tx_id.to_string())
            .collect();
        links.accepted = self
            .transactions
            .iter()
            .filter(|t| {
                !t.splits.is_empty() || t.category_id.is_some_and(|id| kinds.contains_key(&id))
            })
            .filter_map(|t| t.id)
            .collect();
        for (pos, mut t) in self.transactions.into_iter().enumerate() {
            let id = t.id.map_or_else(|| format!("row:{pos}"), |n| n.to_string());
            let account = t.account_id.to_string();
            accounts.entry(t.account_id).or_insert_with(|| Account {
                id: AccountId(account.clone()),
                off_budget: false,
            });
            let date = t
                .date
                .get(..10)
                .ok_or_else(|| err("invalid_date", &id))?
                .to_owned();
            let operation = links.operation(&mut t, &id, &kinds)?;
            facts.push(Fact {
                movement: Movement {
                    id,
                    account,
                    date,
                    amount: t.amount.to_string(),
                    currency: currency.clone(),
                },
                operation,
                hidden: t.hidden,
                known: None,
                source: t.source,
                description: t.description,
            });
        }
        if let Some(id) = links.pairs.keys().next() {
            return Err(err("missing_leg", &id.to_string()));
        }
        Book::compile_import(
            State {
                facts,
                currency,
                accounts: accounts.into_values().collect(),
                groups,
                categories,
                assignments,
            },
            &links.legacy,
            &links.isolated,
            &manual_pairs,
        )
    }
}
impl Links {
    fn operation(
        &mut self,
        t: &mut Transaction,
        id: &str,
        kinds: &Map<i64, Group>,
    ) -> Result<Option<Operation>> {
        Ok(if let Some(j) = t.id.and_then(|n| self.pairs.remove(&n)) {
            Some(Operation::Transfer {
                credit: FactId(j.to_string()),
                fee: None,
                category: None,
            })
        } else if t.id.is_some_and(|n| self.linked.contains(&n)) {
            None
        } else if t.transfer_id.is_some() || t.source.as_deref() == Some("transfer") {
            self.isolated.insert(id.to_owned());
            None
        } else if t.source.as_deref() == Some("adjustment") {
            Some(Operation::Adjustment)
        } else if let Some(p) = t.refund_of_id {
            if self.accepted.contains(&p) {
                Some(Operation::Refund {
                    purchase: FactId(p.to_string()),
                    part: t.refund_part_id.take().map(PartId),
                })
            } else if t.category_id.is_none() {
                None
            } else {
                return Err(err("missing_target", id));
            }
        } else {
            self.classify(t, id, kinds)?
        })
    }
    fn classify(
        &mut self,
        t: &mut Transaction,
        id: &str,
        kinds: &Map<i64, Group>,
    ) -> Result<Option<Operation>> {
        Ok(
            if let Some(kind) = t
                .splits
                .first()
                .map(|s| s.category_id)
                .or(t.category_id)
                .and_then(|n| kinds.get(&n))
            {
                let income = *kind == Group::Income;
                let parts = allocations(t, id)?;
                let category = if parts.is_empty() {
                    t.category_id.map(|v| CategoryId(v.to_string()))
                } else {
                    None
                };
                if (t.amount > 0) != income {
                    self.legacy.insert(id.to_owned());
                }
                if t.amount == 0 {
                    None
                } else if income {
                    Some(Operation::Income { category, parts })
                } else {
                    Some(Operation::Expense { category, parts })
                }
            } else {
                None
            },
        )
    }
}
fn allocations(t: &mut Transaction, id: &str) -> Result<Vec<Allocation>> {
    let mut parts = vec![];
    for part in std::mem::take(&mut t.splits) {
        if part.amount.signum() != t.amount.signum() {
            return Err(err("invalid_allocation", id));
        }
        parts.push(Allocation {
            id: PartId(match part.uid {
                Some(uid) if !uid.is_empty() => uid,
                _ => identity(&part.id)?,
            }),
            category: CategoryId(part.category_id.to_string()),
            amount: part.amount.unsigned_abs().to_string(),
        });
    }
    Ok(parts)
}
