use mfk::conversion::{ConversionError, Rate, convert_minor};
use proptest::prelude::*;

fn rate(n: i64, d: i64) -> Rate {
    Rate::new(n, d).unwrap()
}

#[test]
fn rounds_only_the_final_cross_rate_to_nearest_even() {
    for (amount, expected) in [(0, 0), (1, 0), (3, 2), (5, 2), (7, 4)] {
        for sign in [-1, 1] {
            assert_eq!(
                convert_minor(sign * amount, rate(1, 3), rate(2, 3)),
                Ok(sign * expected)
            );
        }
    }
    assert_eq!(convert_minor(1, rate(2, 5), rate(1, 3)), Ok(1));
    assert_eq!(convert_minor(-1, rate(4, 5), rate(3, 10)), Ok(-3));
}

#[test]
fn narrows_only_after_rounding() {
    let max = i64::MAX;
    for amount in [i64::MIN, max] {
        assert_eq!(
            convert_minor(amount, rate(max, max - 1), rate(max, max - 1)),
            Ok(amount)
        );
        assert_eq!(
            convert_minor(amount, rate(max, 1), rate(1, max)),
            Err(ConversionError::Overflow)
        );
    }
    assert_eq!(
        convert_minor(max, rate(max, max - 1), rate(1, 1)),
        Err(ConversionError::Overflow)
    );
}

#[test]
fn rejects_nonpositive_components() {
    for (n, d) in [(0, 1), (1, 0), (-1, 1), (1, -1)] {
        assert_eq!(Rate::new(n, d), Err(ConversionError::InvalidRate));
    }
}

fn quote() -> impl Strategy<Value = (i64, i64)> {
    (1..=10_000i64, 1..=10_000i64)
}

proptest! {
    #[test]
    fn identity(amount in any::<i64>(), n in 1..=i64::MAX, d in 1..=i64::MAX) {
        let same = rate(n, d);
        prop_assert_eq!(convert_minor(amount, same, same), Ok(amount));
    }

    #[test]
    fn sign_symmetry(amount in 0..=1_000_000_000i64, (sn, sd) in quote(), (dn, dd) in quote()) {
        let convert = |a| convert_minor(a, rate(sn, sd), rate(dn, dd)).unwrap();
        prop_assert_eq!(convert(-amount), -convert(amount));
    }

    #[test]
    fn scaling_either_quote_preserves_value(amount in any::<i64>(), (sn, sd) in quote(), (dn, dd) in quote(), k in 1..=1_000_000i64) {
        let expected = convert_minor(amount, rate(sn, sd), rate(dn, dd));
        prop_assert_eq!(&convert_minor(amount, rate(sn * k, sd * k), rate(dn, dd)), &expected);
        prop_assert_eq!(convert_minor(amount, rate(sn, sd), rate(dn * k, dd * k)), expected);
    }

    #[test]
    fn monotonicity(a in -1_000_000_000..=1_000_000_000i64, b in -1_000_000_000..=1_000_000_000i64, (sn, sd) in quote(), (dn, dd) in quote()) {
        let convert = |x| convert_minor(x, rate(sn, sd), rate(dn, dd)).unwrap();
        prop_assert!(convert(a.min(b)) <= convert(a.max(b)));
    }
}

proptest! {
    #![proptest_config(ProptestConfig { cases: 4096, rng_seed: proptest::test_runner::RngSeed::Fixed(424243), ..Default::default() })]
    #[test]
    fn closest_integer_or_overflow(amount in any::<i64>(), (sn, sd) in quote(), (dn, dd) in quote()) {
        // Bounded quotes keep the reference within i128. Compare exact distances
        // to the two neighboring integers, preferring the even one on a tie.
        let n = i128::from(amount) * i128::from(sn) * i128::from(dd);
        let d = i128::from(sd) * i128::from(dn);
        let floor = n.div_euclid(d);
        let nearest = [floor, floor + 1].into_iter()
            .min_by_key(|x| ((x * d - n).abs(), x.rem_euclid(2))).unwrap();
        let expected = i64::try_from(nearest).map_err(|_| ConversionError::Overflow);
        prop_assert_eq!(convert_minor(amount, rate(sn, sd), rate(dn, dd)), expected);
    }
}
