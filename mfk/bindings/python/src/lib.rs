use pyo3::prelude::*;

#[pymodule]
mod monori_mfk {
    use super::*;
    #[pyfunction]
    fn budget_basis(py: Python<'_>, snapshot: &[u8], floor: &str) -> PyResult<Vec<u8>> {
        py.detach(|| mfk::BudgetBasis::export(snapshot, floor))
            .map_err(pyo3::exceptions::PyValueError::new_err)
    }
    #[pyfunction]
    fn calculate(input: &str) -> String {
        mfk::calculate(input)
    }

    #[pyclass]
    struct Session(mfk::Session);
    #[pymethods]
    impl Session {
        #[new]
        fn new(state: &str) -> PyResult<Self> {
            mfk::Session::load(state)
                .map(Self)
                .map_err(pyo3::exceptions::PyValueError::new_err)
        }
        fn execute(&self, action: &str) -> String {
            self.0.execute(action)
        }
    }
}
