use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

const MAGIC: &[u8] = b"MFKL\x01";
const MAX_ROWS: usize = 5000;
#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Split {
    pub id: i64,
    pub uid: Option<String>,
    pub category_id: i64,
    pub amount: i64,
    pub comment: String,
}
#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Row {
    pub id: i64,
    pub date: String,
    pub amount: i64,
    pub description: String,
    pub mcc: String,
    pub comment: String,
    pub source: String,
    pub hidden: bool,
    pub bank_category: String,
    pub category_id: Option<i64>,
    pub account_id: i64,
    pub transfer_id: Option<String>,
    pub refund_of_id: Option<i64>,
    pub refund_part_id: Option<String>,
    pub refund_ids: Vec<i64>,
    pub currency: String,
    pub card: String,
    pub bank_url: Option<String>,
    pub splits: Vec<Split>,
    pub refund_amounts: BTreeMap<String, i64>,
}

#[derive(Serialize, Deserialize)]
pub struct Page {
    pub total: u32,
    pub rows: Vec<Row>,
}
impl Page {
    pub fn encode(&self) -> Result<Vec<u8>, String> {
        if self.rows.len() > MAX_ROWS {
            return Err("ledger_page_too_large".into());
        }
        let mut bytes = MAGIC.to_vec();
        bytes.extend(postcard::to_allocvec(self).map_err(|_| "invalid_ledger")?);
        Ok(bytes)
    }
    pub fn load(bytes: &[u8]) -> Result<Self, String> {
        let body = bytes.strip_prefix(MAGIC).ok_or("unsupported_ledger")?;
        let (page, rest) = postcard::take_from_bytes::<Self>(body).map_err(|_| "invalid_ledger")?;
        if !rest.is_empty() || page.rows.len() > MAX_ROWS {
            return Err("invalid_ledger".into());
        }
        Ok(page)
    }
    pub fn window(&self, offset: u32, limit: u32, category: Option<i64>) -> Vec<&Row> {
        self.rows
            .iter()
            .filter(|row| {
                category.is_none_or(|id| {
                    row.category_id == Some(id)
                        || row.splits.iter().any(|part| part.category_id == id)
                })
            })
            .skip(offset as usize)
            .take(limit as usize)
            .collect()
    }
}
