use time::{Date, macros::date};

fn confirmed_pair_at(debit: Date, credit: Date, amount: i64, cutoff: Date) -> [i128; 3] {
    assert!(amount > 0 && debit <= credit);
    let outgoing = i128::from(amount) * i128::from(debit <= cutoff);
    let incoming = i128::from(amount) * i128::from(credit <= cutoff);
    [-outgoing, incoming, outgoing - incoming]
}

#[test]
fn compare_transit_to_bank_only_at_month_end() {
    let debit = date!(2026 - 01 - 31);
    let credit = date!(2026 - 02 - 01);
    let amount = 5_000_000;
    for (as_of, expected) in [
        (date!(2026 - 01 - 30), [0, 0, 0]),
        (debit, [-5_000_000, 0, 5_000_000]),
        (credit, [-5_000_000, 5_000_000, 0]),
    ] {
        let changes = confirmed_pair_at(debit, credit, amount, as_of);
        assert_eq!(changes, expected);
        assert_eq!(changes.iter().sum::<i128>(), 0);
    }
}
