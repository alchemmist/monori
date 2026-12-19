use crate::model::{Book, Operation};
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
    pub fn postings(&self, i: usize) -> [Option<Posting>; 2] {
        let entry = &self.entries[i];
        let bank = i128::from(entry.amount.minor());
        if entry.peer.is_some() {
            let fee = i128::from(entry.fee);
            return [
                Some(Posting {
                    kind: Kind::Transfer,
                    bank: bank + fee,
                }),
                (fee > 0).then_some(Posting {
                    kind: Kind::Expense,
                    bank: -fee,
                }),
            ];
        }
        let kind = match self.state.facts[i].operation {
            None => return [None, None],
            Some(Operation::Income { .. }) => Kind::Income,
            Some(Operation::Expense { .. }) => Kind::Expense,
            Some(Operation::Refund { .. }) => Kind::Refund,
            Some(Operation::OpeningBalance) => Kind::OpeningBalance,
            Some(Operation::Adjustment) => Kind::Adjustment,
            Some(Operation::Transfer { .. }) => unreachable!("validated transfers have two legs"),
        };
        [Some(Posting { kind, bank }), None]
    }
}
