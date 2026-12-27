use ethnum::I256;

#[derive(Debug, PartialEq, Eq)]
pub enum ConversionError {
    InvalidRate,
    Overflow,
}

/// Quotes are exact RUB per unit. Both currencies have two decimal places.
pub fn convert_minor(
    amount: i64,
    source: (i64, i64),
    destination: (i64, i64),
) -> Result<i64, ConversionError> {
    let (sn, sd) = source;
    let (dn, dd) = destination;
    if sn <= 0 || sd <= 0 || dn <= 0 || dd <= 0 {
        return Err(ConversionError::InvalidRate);
    }
    // Three i64 factors need up to 190 signed bits before the single rounding step.
    let numerator = I256::from(amount) * I256::from(sn) * I256::from(dd);
    let denominator = I256::from(sd) * I256::from(dn);
    let quotient = numerator / denominator;
    let twice_remainder = (numerator % denominator).abs() * 2;
    let round_away =
        twice_remainder > denominator || (twice_remainder == denominator && quotient % 2 != 0);
    let rounded = if round_away {
        quotient + numerator.signum()
    } else {
        quotient
    };
    i64::try_from(rounded).map_err(|_| ConversionError::Overflow)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rounds_only_the_final_cross_rate_to_nearest_even() {
        for (amount, expected) in [(0, 0), (1, 0), (3, 2), (5, 2), (7, 4)] {
            for sign in [-1, 1] {
                assert_eq!(
                    convert_minor(sign * amount, (1, 3), (2, 3)),
                    Ok(sign * expected)
                );
            }
        }
        assert_eq!(convert_minor(1, (2, 5), (1, 3)), Ok(1));
        assert_eq!(convert_minor(-1, (4, 5), (3, 10)), Ok(-3));
    }

    #[test]
    fn narrows_only_after_rounding() {
        let max = i64::MAX;
        for amount in [i64::MIN, max] {
            assert_eq!(
                convert_minor(amount, (max, max - 1), (max, max - 1)),
                Ok(amount)
            );
            assert_eq!(
                convert_minor(amount, (max, 1), (1, max)),
                Err(ConversionError::Overflow)
            );
        }
        assert_eq!(
            convert_minor(max, (max, max - 1), (1, 1)),
            Err(ConversionError::Overflow)
        );
    }

    #[test]
    fn rejects_invalid_quotes_even_for_zero() {
        for bad in [(0, 1), (1, 0), (-1, 1), (1, -1)] {
            assert_eq!(
                convert_minor(0, bad, (1, 1)),
                Err(ConversionError::InvalidRate)
            );
            assert_eq!(
                convert_minor(0, (1, 1), bad),
                Err(ConversionError::InvalidRate)
            );
        }
    }
}
