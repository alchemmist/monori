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
    fn budget_table(py: Python<'_>, packet: &[u8], year: u16) -> PyResult<Vec<u8>> {
        py.detach(|| {
            let basis = mfk::BudgetBasis::load(packet)?;
            let table = basis.table(&format!("{year:04}-12"), &[])?;
            let categories = table[1] as usize;
            let groups = table[2] as usize;
            let header = 3 + categories + groups;
            let year_size = 12 * (4 * categories + 3 * groups + 6);
            if table.len() < header + year_size || !(table.len() - header).is_multiple_of(year_size)
            {
                return Err("invalid_range".to_string());
            }
            let size = (table.len() - header).min(2 * year_size);
            Ok(table[..header]
                .iter()
                .chain(&table[table.len() - size..])
                .flat_map(|value| value.to_le_bytes())
                .collect())
        })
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
