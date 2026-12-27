use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub fn convert_minor(
    amount: &str,
    src_num: &str,
    src_den: &str,
    dst_num: &str,
    dst_den: &str,
) -> Result<String, String> {
    fn integer(text: &str) -> Result<i64, String> {
        text.parse::<i64>()
            .ok()
            .filter(|n| n.to_string() == text)
            .ok_or_else(|| "invalid integer".to_owned())
    }
    use mfk::conversion::{self, ConversionError, Rate};
    let map_error = |error| match error {
        ConversionError::InvalidRate => "InvalidRate".to_owned(),
        ConversionError::Overflow => "Overflow".to_owned(),
    };
    let amount = integer(amount)?;
    let source = Rate::new(integer(src_num)?, integer(src_den)?).map_err(map_error)?;
    let destination = Rate::new(integer(dst_num)?, integer(dst_den)?).map_err(map_error)?;
    conversion::convert_minor(amount, source, destination)
        .map(|amount| amount.to_string())
        .map_err(map_error)
}

#[wasm_bindgen]
pub fn calculate(input: &str) -> String {
    mfk::calculate(input)
}

#[wasm_bindgen]
pub struct Session(mfk::Session);
#[wasm_bindgen]
impl Session {
    #[wasm_bindgen(constructor)]
    pub fn new(state: &str) -> Result<Self, String> {
        mfk::Session::load(state).map(Self)
    }
    pub fn budget_table(&self, action: &str) -> Result<Vec<i64>, String> {
        self.0.budget_table(action)
    }
    pub fn execute(&self, action: &str) -> String {
        self.0.execute(action)
    }
}

#[wasm_bindgen]
pub struct BudgetBasis(mfk::BudgetBasis);
#[wasm_bindgen]
impl BudgetBasis {
    #[wasm_bindgen(constructor)]
    pub fn new(packet: &[u8]) -> Result<Self, String> {
        mfk::BudgetBasis::load(packet).map(Self)
    }
    pub fn table(&self, through: &str, edits: &[i64]) -> Result<Vec<i64>, String> {
        self.0.table(through, edits)
    }
}

#[wasm_bindgen]
pub struct LedgerPage(mfk::ledger::Page);
#[wasm_bindgen]
impl LedgerPage {
    /// Fixed-width storage directory: end offset, transaction ID, content digest.
    pub fn record_layout(packet: &[u8]) -> Result<Vec<u8>, String> {
        use sha2::{Digest, Sha256};
        let rows = mfk::ledger::Page::record_layout(packet)?;
        let mut layout = Vec::with_capacity(rows.len() * 44);
        let mut start = 0;
        for (id, end) in rows {
            layout.extend(end.to_le_bytes());
            layout.extend(id.to_le_bytes());
            layout.extend(Sha256::digest(&packet[start..end as usize]));
            start = end as usize;
        }
        Ok(layout)
    }
    #[wasm_bindgen(constructor)]
    pub fn new(packet: &[u8]) -> Result<Self, String> {
        mfk::ledger::Page::load(packet).map(Self)
    }
    pub fn from_records(packet: &[u8], count: u32) -> Result<Self, String> {
        mfk::ledger::Page::from_records(packet, count).map(Self)
    }
    pub fn total(&self) -> u32 {
        self.0.total
    }
    pub fn count(&self) -> u32 {
        self.0.rows.len() as u32
    }
    pub fn window(
        &self,
        offset: u32,
        limit: u32,
        category: Option<i64>,
    ) -> Result<JsValue, JsValue> {
        use serde::Serialize;
        self.0
            .window(offset, limit, category)
            .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
            .map_err(Into::into)
    }
}

#[wasm_bindgen]
pub struct Ledger(mfk::ledger::Ledger);
#[wasm_bindgen]
impl Ledger {
    #[wasm_bindgen(constructor)]
    pub fn new(seed: JsValue) -> Result<Ledger, JsValue> {
        let mut rows: Vec<mfk::ledger::Row> = serde_wasm_bindgen::from_value(seed)?;
        rows.reverse();
        let mut ledger = mfk::ledger::Ledger::default();
        ledger.append(mfk::ledger::Page {
            total: rows.len() as u32,
            rows,
        })?;
        Ok(Self(ledger))
    }
    pub fn append(&mut self, page: LedgerPage) -> Result<(), String> {
        self.0.append(page.0)
    }
    pub fn window(&self, offset: u32, limit: u32) -> Result<JsValue, JsValue> {
        use serde::Serialize;
        self.0
            .window(offset, limit)
            .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
            .map_err(Into::into)
    }
    pub fn balances(&self, metadata: &str) -> Result<String, String> {
        self.0.balances(metadata)
    }
    pub fn bounds(&self) -> Vec<String> {
        self.0.bounds()
    }
    pub fn budget_basis(&self, metadata: &str) -> Result<Vec<u8>, String> {
        self.0.budget_basis(metadata)
    }
    pub fn session(&self, metadata: &str) -> Result<Session, String> {
        self.0.session(metadata).map(Session)
    }
    pub fn selection(&self, ids: &[i64]) -> Result<JsValue, JsValue> {
        use serde::Serialize;
        self.0
            .selection(ids)?
            .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
            .map_err(Into::into)
    }
    pub fn facets(&self) -> Result<JsValue, JsValue> {
        use serde::Serialize;
        self.0
            .facets()
            .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
            .map_err(Into::into)
    }
    pub fn positions(&self, keys: &[i64]) -> Result<Vec<u32>, String> {
        self.0.physical_positions(keys)
    }
    pub fn category_usage(&self) -> Result<JsValue, JsValue> {
        serde_wasm_bindgen::to_value(&self.0.category_usage()).map_err(Into::into)
    }
    pub fn table(&self, query: JsValue) -> Result<LedgerTable, JsValue> {
        Ok(LedgerTable(
            self.0.table(serde_wasm_bindgen::from_value(query)?),
        ))
    }
    pub fn select(&self, filter: JsValue) -> Result<Vec<u32>, JsValue> {
        Ok(self.0.select(serde_wasm_bindgen::from_value(filter)?))
    }
    pub fn lookup(&self, id: i64) -> Result<JsValue, JsValue> {
        use serde::Serialize;
        self.0
            .lookup(id)
            .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
            .map_err(Into::into)
    }
}

#[wasm_bindgen]
pub fn apply_ledger_delta(base: &[u8], delta: &[u8]) -> Result<Vec<u8>, String> {
    mfk::ledger::Page::apply(base, delta)
}

#[wasm_bindgen]
pub struct LedgerTable(mfk::ledger::Table);
#[wasm_bindgen]
impl LedgerTable {
    pub fn summary(&self) -> Result<JsValue, JsValue> {
        use serde::Serialize;
        self.0
            .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
            .map_err(Into::into)
    }
    pub fn keys(self) -> Vec<i64> {
        self.0.keys
    }
}
