use wasm_bindgen::prelude::*;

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
    #[wasm_bindgen(constructor)]
    pub fn new(packet: &[u8]) -> Result<Self, String> {
        mfk::ledger::Page::load(packet).map(Self)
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
    pub fn table(&self, query: JsValue) -> Result<JsValue, JsValue> {
        use serde::Serialize;
        self.0
            .table(serde_wasm_bindgen::from_value(query)?)
            .serialize(&serde_wasm_bindgen::Serializer::json_compatible())
            .map_err(Into::into)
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
