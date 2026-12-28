use super::*;
type Rankings = [Vec<(i128, CategoryId)>; 2];
impl Reports {
    pub(super) fn category_series(&self, s: &State) -> Result<(Map<CategoryId, Value>, Rankings)> {
        let mut ranked = [vec![], vec![]];
        let mut categories = Map::new();
        for (id, series) in &self.matrix {
            let total = series.values().sum::<i128>();
            let mut values = Map::new();
            let mut yearly = Map::<i32, i128>::new();
            if let (Some(first), Some(last)) = (series.keys().next(), series.keys().next_back()) {
                for t in first.0..=last.0 {
                    let p = Period(t);
                    let v = series.get(&p).copied().unwrap_or_default();
                    values.insert(p.label(), money(v)?);
                    *yearly.entry(t / 12).or_default() += v;
                }
            }
            let yearly = yearly
                .into_iter()
                .map(|(k, v)| Ok((k, money(v)?)))
                .collect::<Result<Map<_, _>>>()?;
            categories.insert(
                id.clone(),
                json!({"total":money(total)?,"months":values,"years":yearly}),
            );
            if series.values().any(|n| *n != 0) {
                let c = s
                    .categories
                    .binary_search_by(|c| c.id.cmp(id))
                    .map_err(|_| err("missing_category", &id.0))?;
                let k = usize::from(s.groups[&s.categories[c].group] != Group::Income);
                ranked[k].push((total, id.clone()));
            }
        }
        Ok((categories, ranked))
    }
    pub(super) fn ranks(&self, ranked: Rankings, limit: usize) -> Result<Vec<Value>> {
        let mut ranks = vec![];
        for mut list in ranked {
            list.sort_by_key(|v| std::cmp::Reverse(v.0));
            let mut other = Map::<String, i128>::new();
            let mut top = vec![];
            for (i, (_, id)) in list.into_iter().enumerate() {
                if i < limit {
                    top.push(id);
                } else {
                    for (p, v) in &self.matrix[&id] {
                        *other.entry(p.label()).or_default() += v;
                    }
                }
            }
            let mut other_years = Map::<String, i128>::new();
            for (p, n) in &other {
                *other_years.entry(p[..4].to_owned()).or_default() += n;
            }
            let other_total = money(other.values().sum())?;
            let other_years = other_years
                .into_iter()
                .map(|(k, n)| Ok((k, money(n)?)))
                .collect::<Result<Map<_, _>>>()?;
            let other = other
                .into_iter()
                .map(|(k, v)| Ok((k, money(v)?)))
                .collect::<Result<Map<_, _>>>()?;
            ranks.push(json!({"top":top,"other":other,"years":other_years,"total":other_total}));
        }
        Ok(ranks)
    }
}
