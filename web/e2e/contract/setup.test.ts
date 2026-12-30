import test from "node:test";
import assert from "node:assert/strict";
import { checkScenarios, compare, inventory } from "./setup.ts";

const file = "ledger.household.ts";
const action =
    'test("external update", async()=>{await request.post("/api/transactions", {data: body});});';
const entry = inventory(file, action)[0];
assert.ok(entry);
const policy = {
    kind: "action",
    reason: "Apply a second-client edit after observing the old page.",
    calls: [`${entry.method}:${entry.hash}`],
};
for (const source of [
    "await user.api.createAccount({})",
    'await api?.createCategory("Food",id)',
    'await api["setBudget"](args)',
    "await request.patch(url, body)",
    "await request[verb](url)",
    'await fetch(url,{method:"POST"})',
    "await api.addTransaction(body)",
    "await context.request.delete(path)",
]) {
    await test(`reject setup: ${source}`, () => assert.equal(compare(file, source).length, 1));
}
await test("no stale or duplicate approved operations", () => {
    assert.deepEqual(compare(file, action, policy), []);
    assert.equal(compare(file, action + action, policy).length, 1);
    assert.equal(compare(file, "", policy).length, 1);
    assert.ok(compare(file, action.replace("transactions", "accounts"), policy).length);
    assert.ok(compare(file, action.replace("external update", "before login"), policy).length);
    assert.ok(compare(file, action, { ...policy, reason: "" }).length);
});
await test("no match on selectors, comments, reads or response assertions", () => {
    assert.deepEqual(
        compare(
            file,
            `// await api.setBudget()
        const label = 'api.createAccount()';await page.getByText(label).click();
        await household.snapshot();await request.get('/api/snapshot');
        await page.waitForResponse(r=>r.request().method()==='POST');`,
        ),
        [],
    );
});
for (const source of [
    "const write=user.api.addTransaction;write({})",
    "const {createAccount:go}=api;go()",
    'import {api} from "../../src/api.js";',
]) {
    await test(`reject setup alias: ${source}`, () =>
        assert.throws(() => compare(file, source), /do not/));
}
await test("changing a focused scenario invalidates the action exception", () => {
    const source = action.replace("test(", 'scenario("activity")(');
    const [reviewed] = inventory(file, source);
    assert.ok(reviewed);
    const exception = { ...policy, calls: [`${reviewed.method}:${reviewed.hash}`] };
    assert.deepEqual(compare(file, source, exception), []);
    assert.ok(compare(file, source.replace("activity", "unused"), exception).length);
});
await test("an old setup exemption cannot be reintroduced", () => {
    assert.match(
        compare(file, action, { ...policy, kind: "legacy" }).join(" "),
        /missing reviewed setup policy/,
    );
});

await test("household tests must request the fixture selected by their declaration", () => {
    const imports = 'import {test, scenario, claim} from "./fixtures/household.js";';
    const full = 'test("ledger", async ({household}) => {});';
    const focused = 'scenario("goal")("progress", async ({prepared}) => {});';
    assert.deepEqual(checkScenarios(file, imports + full + focused), []);
    for (const invalid of [
        full.replace("household", "page"),
        focused.replace("prepared", "household"),
        focused.replace('"goal"', '"unknown"'),
        focused.replace('"goal"', '"sync"'),
        focused.replace('"goal"', '"constructor"'),
        focused.replace('"goal"', "key"),
        full + 'claim(baseURL, "missing");',
        "",
    ])
        assert.ok(checkScenarios(file, imports + invalid).length, invalid);
    assert.ok(checkScenarios(file, full).length);
});
