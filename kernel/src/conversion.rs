use ethnum::I256;

#[derive(Debug, PartialEq, Eq)]
pub enum ConversionError {
    InvalidRate,
    Overflow,
}

/// Exact RUB per major currency unit.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rate {
    numerator: i64,
    denominator: i64,
}

impl Rate {
    pub fn new(numerator: i64, denominator: i64) -> Result<Self, ConversionError> {
        if numerator <= 0 || denominator <= 0 {
            return Err(ConversionError::InvalidRate);
        }
        Ok(Self {
            numerator,
            denominator,
        })
    }
}

/// Both currencies have two decimal places. Round once, breaking ties to even.
pub fn convert_minor(amount: i64, source: Rate, destination: Rate) -> Result<i64, ConversionError> {
    // Three i64 factors need up to 190 signed bits before the single rounding step.
    let numerator =
        I256::from(amount) * I256::from(source.numerator) * I256::from(destination.denominator);
    let denominator = I256::from(source.denominator) * I256::from(destination.numerator);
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
