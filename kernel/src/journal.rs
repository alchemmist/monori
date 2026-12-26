use crate::model::{Book, Operation, Result};
use serde::Serialize;

#[derive(Clone, Copy, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Kind {
    Income,
    Expense,
    Refund,
    Transfer,
    OpeningBalance,
    Adjustment,
}

pub(crate) struct Posting {
    pub kind: Kind,
    pub bank: i128,
}
impl Posting {
    pub fn offset(&self) -> i128 {
        -self.bank
    }
    pub fn counter(&self) -> &'static str {
        match self.kind {
            Kind::Income => "income",
            Kind::Expense | Kind::Refund => "expense",
            Kind::Transfer => "clearing",
            Kind::OpeningBalance | Kind::Adjustment => "equity",
        }
    }
}
impl Book {
    pub fn postings(&self, i: usize) -> Result<[Option<Posting>; 2]> {
        let entry = &self.entries[i];
        let bank = i128::from(entry.reported.minor());
        if entry.peer.is_some() || entry.isolated {
            let fee = i128::from(entry.fee);
            return Ok([
                Some(Posting {
                    kind: Kind::Transfer,
                    bank: bank + fee,
                }),
                (fee > 0).then_some(Posting {
                    kind: Kind::Expense,
                    bank: -fee,
                }),
            ]);
        }
        let kind = match self.state.facts[i].operation {
            None => return Ok([None, None]),
            Some(Operation::Income { .. }) => Kind::Income,
            Some(Operation::Expense { .. }) => Kind::Expense,
            Some(Operation::Refund { .. }) => Kind::Refund,
            Some(Operation::OpeningBalance) => Kind::OpeningBalance,
            Some(Operation::Adjustment) => Kind::Adjustment,
            Some(Operation::Transfer { .. }) => {
                return Err(self.state.facts[i].movement.error("missing_leg"));
            }
        };
        Ok([Some(Posting { kind, bank }), None])
    }
}
