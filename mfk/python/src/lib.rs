use pyo3::prelude::*;

#[pymodule]
mod monori_mfk {
    use super::*;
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
