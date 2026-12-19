use pyo3::prelude::*;

#[pymodule]
mod monori_mfk {
    use super::*;
    #[pyfunction]
    fn calculate(input: &str) -> String {
        mfk::calculate(input)
    }
}
