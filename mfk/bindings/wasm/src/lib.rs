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
