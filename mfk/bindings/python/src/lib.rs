use pyo3::prelude::*;

#[pymodule]
mod monori_mfk {
    use super::*;
    use mfk::ledger::{Page, Row, Split};
    use std::collections::BTreeMap;
    fn split(row: Bound<'_, PyAny>) -> PyResult<Split> {
        Ok(Split {
            id: row.getattr("id")?.extract()?,
            uid: row.getattr("uid")?.extract()?,
            category_id: row.getattr("category_id")?.extract()?,
            amount: row.getattr("amount")?.extract()?,
            comment: row.getattr("comment")?.extract()?,
        })
    }
    fn transaction(row: Bound<'_, PyAny>) -> PyResult<Row> {
        let amounts: BTreeMap<i64, i64> = row.getattr("refund_amounts")?.extract()?;
        Ok(Row {
            id: row.getattr("id")?.extract()?,
            date: row.getattr("date")?.extract()?,
            amount: row.getattr("amount")?.extract()?,
            base_amount: row.getattr("base_amount")?.extract()?,
            account_amount: row.getattr("account_amount")?.extract()?,
            description: row.getattr("description")?.extract()?,
            mcc: row.getattr("mcc")?.extract()?,
            comment: row.getattr("comment")?.extract()?,
            source: row.getattr("source")?.extract()?,
            hidden: row.getattr("hidden")?.extract()?,
            bank_category: row.getattr("bank_category")?.extract()?,
            category_id: row.getattr("category_id")?.extract()?,
            account_id: row.getattr("account_id")?.extract()?,
            transfer_id: row.getattr("transfer_id")?.extract()?,
            refund_of_id: row.getattr("refund_of_id")?.extract()?,
            refund_part_id: row.getattr("refund_part_id")?.extract()?,
            refund_ids: row.getattr("refund_ids")?.extract()?,
            currency: row.getattr("currency")?.extract()?,
            card: row.getattr("card")?.extract()?,
            bank_url: row.getattr("bank_url")?.extract()?,

            refund_amounts: amounts
                .into_iter()
                .map(|(id, value)| (id.to_string(), value))
                .collect(),
            splits: row
                .getattr("splits")?
                .try_iter()?
                .map(|part| split(part?))
                .collect::<PyResult<_>>()?,
        })
    }
    #[pyfunction]
    fn ledger_page(py: Python<'_>, total: u32, rows: &Bound<'_, PyAny>) -> PyResult<Vec<u8>> {
        let page = Page {
            total,
            rows: rows
                .try_iter()?
                .map(|row| transaction(row?))
                .collect::<PyResult<_>>()?,
        };
        py.detach(|| page.encode())
            .map_err(pyo3::exceptions::PyValueError::new_err)
    }
    #[pyfunction]
    fn ledger_delta(py: Python<'_>, base: &[u8], target: &[u8]) -> PyResult<Vec<u8>> {
        py.detach(|| Page::delta(base, target))
            .map_err(pyo3::exceptions::PyValueError::new_err)
    }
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
