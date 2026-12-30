use proptest::{prelude::*, test_runner::RngSeed};
use serde_json::{Value, json};

const DATES: [&str; 3] = ["2023-12-31", "2024-01-01", "2024-02-29"];
const CATS: [&str; 2] = ["food", "rent"];
type Step = (u8, usize, usize, usize, i64);

fn history(size: usize) -> impl Strategy<Value = Vec<Step>> {
    // Every edit runs initially. On failure shrink whole blocks, then single
    // edits, then their parameters. IDs are resolved anew on each replay.
    let mask = |n: usize| prop::collection::vec(prop::bool::weighted(1.0), n);
    let step = (0u8..=6, 0..12usize, 0..3usize, 0..2usize, 1..10000i64);
    const BLOCK: usize = 32;
    (
        mask(size.div_ceil(BLOCK)),
        mask(size),
        prop::collection::vec(step, size),
    )
        .prop_map(|(blocks, keep, steps)| {
            steps
                .into_iter()
                .enumerate()
                .filter_map(|(i, step)| (blocks[i / BLOCK] && keep[i]).then_some(step))
                .collect()
        })
}

#[derive(Clone, Copy)]
struct Entry {
    month: usize,
    category: usize,
    amount: i64,
}

#[derive(Default)]
struct Model {
    rows: [Option<Entry>; 12],
    generations: [usize; 12],
    archived: [bool; 2],
    plan: [[i64; 2]; 3],
}

impl Model {
    fn edit(&mut self, (kind, slot, month, category, n): Step) -> Value {
        let id = format!("tx{slot}-{}", self.generations[slot]);
        let cat = CATS[category];
        if kind == 0 {
            self.archived[category] = !self.archived[category];
            return json!({"set_category":{"id":cat,"group":"x","archived":self.archived[category]}});
        }
        if kind == 1 {
            self.plan[month][category] = n;
            return json!({"assign":{"category":cat,"period":&DATES[month][..7],"amount":n.to_string()}});
        }
        if kind == 2 && self.rows[slot].take().is_some() {
            self.generations[slot] += 1;
            return json!({"delete":id});
        }
        let (amount, operation) = if kind == 3 {
            (n, json!({"income":{"category":"pay"}}))
        } else {
            (-n, json!({"expense":{"category":cat}}))
        };
        let row = Entry {
            month,
            category,
            amount,
        };
        let change = if self.rows[slot].replace(row).is_some() {
            "replace"
        } else {
            "insert"
        };
        json!({(change):{"movement":{"id":id,"amount":amount.to_string(),"account":"a",
            "date":DATES[month],"currency":"RUB"},"operation":operation}})
    }

    fn check(&self, response: &Value) {
        let categories = response["state"]["categories"].as_array().unwrap();
        for (i, id) in CATS.iter().enumerate() {
            let category = categories.iter().find(|c| c["id"] == *id).unwrap();
            assert_eq!(category["archived"], self.archived[i]);
        }
        let effects = &response["effects"];
        let mut bank = 0;
        let mut balances = [0i64; 2];
        for (i, date) in DATES.iter().enumerate() {
            let month = &effects["budget"]["months"][&date[..7]];
            let mut income = 0;
            let mut out = [0; 2];
            for row in self.rows.iter().flatten().filter(|r| r.month == i) {
                bank += row.amount;
                income += row.amount.max(0);
                out[row.category] += row.amount.min(0);
            }
            for (j, cat) in CATS.iter().enumerate() {
                balances[j] = balances[j].max(0) + self.plan[i][j] + out[j];
                let cell = &month["categories"][*cat];
                assert_eq!(cell["assigned"], self.plan[i][j].to_string());
                assert_eq!(cell["balance"], balances[j].to_string());
                assert_eq!(cell["outflow"], out[j].to_string());
            }
            // Expense-only book: cash less signed residual envelopes. This
            // avoids replaying the production prior-deficit recurrence.
            assert_eq!(
                month["available"],
                (bank - balances.iter().sum::<i64>()).to_string()
            );
            assert_eq!(month["income"], income.to_string());
        }
        assert_eq!(
            effects["ledger"]["accounts"]["a"]["accepted"],
            bank.to_string()
        );
    }
}

fn replay(steps: Vec<Step>) {
    let mut model = Model::default();
    let mut state = json!({"currency":"RUB","accounts":["a"],"groups":{"x":"expense","y":"income"},
        "categories":[{"id":"food","group":"x"},{"id":"rent","group":"x"},{"id":"pay","group":"y"}],"facts":[]});
    for step in steps {
        let command = model.edit(step);
        let request = json!({"version":1,"state":state,"action":{"apply":{"commands":[command],
            "context":{"from":"2023-12","as_of":DATES[2],"known_at":DATES[2]}}}});
        let mut response: Value =
            serde_json::from_str(&mfk::calculate(&request.to_string())).unwrap();
        assert!(response.get("error").is_none(), "{response}");
        model.check(&response);
        state = response["state"].take();
    }
}

proptest! {
    #![proptest_config(ProptestConfig {
        cases: 8, rng_seed: RngSeed::Fixed(424242),
        max_shrink_iters: 10000, max_shrink_time: 60000, ..Default::default()
     })]
    #[test]
    fn short_history(steps in history(100)) { replay(steps); }
    #[test]
    #[ignore = "long financial histories"]
    fn long_history(steps in history(2000)) { replay(steps); }
}

proptest! {
    #![proptest_config(ProptestConfig { cases: 256, rng_seed: RngSeed::Fixed(424244), ..Default::default() })]
    #[test]
    fn refund_across_views(net in 0i64..100000, refund in 1i64..100000, assigned in 0i64..100000) {
        let input = json!({"floor":"2023-12","snapshot":{
            "accounts":[{"id":1}],"groups":[{"id":1,"kind":"expense"}],
            "categories":[{"id":1,"groupId":1}],"transactions":[
                {"id":1,"accountId":1,"amount":-net-refund,"date":DATES[0],"categoryId":1},
                {"id":2,"accountId":1,"amount":refund,"date":DATES[2],"refundOfId":1}
            ]}});
        let session = mfk::Session::load(&input.to_string()).unwrap();
        let read = |action: Value| -> Value {
            serde_json::from_str(&session.execute(&action.to_string())).unwrap()
        };
        let dashboard = read(json!({"dashboard":{"today":DATES[2],
            "cumulative":["2023-12","2024-01","2024-02"],"stack":["2023-12"]}}));
        let context = json!({"from":"2023-12","as_of":DATES[2],"known_at":DATES[2]});
        let grid = read(json!({"budget_grid":{"context":context,"budgets":[
            {"year":2023,"month":12,"categoryId":1,"amount":assigned}]}}));
        let ledger = read(json!({"project":context}));
        let months = &grid["budget"]["months"];
        // The bank has two postings. Only the purchase year has consumption.
        assert_eq!(ledger["effects"]["ledger"]["bank"],(-net).to_string());
        assert_eq!(dashboard["value"]["netYtd"],"0");
        assert_eq!(dashboard["value"]["cumulative"]["2023-12"],(-net).to_string());
        assert_eq!(dashboard["value"]["cumulative"]["2024-02"],(-net).to_string());
        assert_eq!(months["2023-12"]["categories"]["1"]["balance"],(assigned-net).to_string());
        assert_eq!(months["2024-02"]["available"],(-assigned.max(net)).to_string());
        assert_eq!(months["2024-02"]["categories"]["1"]["balance"],(assigned-net).max(0).to_string());
    }
}
