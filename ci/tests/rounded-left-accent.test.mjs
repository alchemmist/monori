// Copyright (c) 2026
import assert from "node:assert/strict";
import test from "node:test";
import { scan } from "../quality_graph/checks/rounded-left-accent.mjs";

function check(css, lines = [1]) {
    return scan("web/src/app.css", css, new Set(lines));
}

test("the sidebar's former inset accent is rejected even when only the modifier changed", () => {
    const css = `.sidebar__item {border-radius: var(--m-radius-sm);}
.sidebar__item_active {
  box-shadow: inset 3px 0 var(--m-accent);
  font-weight: 600;
}`;
    assert.equal(check(css, [3]).length, 1);
    assert.equal(check(css, [1]).length, 1);
    assert.deepEqual(check(css, [4]), []);
});

test("matches visible left borders and sharp inset stripes", () => {
    for (const stripe of [
        "border-left: 2px solid var(--m-accent)",
        "border-inline-start: solid 0.25rem currentColor",
        "box-shadow: 0 1px 3px var(--m-text), inset 4px 0 0 0 var(--accent, var(--m-accent))",
        "box-shadow: var(--m-accent) 3px 0 inset",
    ]) {
        assert.equal(check(`.card { border-radius: 6px; ${stripe} }`).length, 1, stripe);
    }
    assert.equal(
        check(`.card {border-radius:4px} .card.active {border-left: 3px solid var(--m-accent)}`)
            .length,
        1,
    );
    assert.equal(
        check(`.a {border-radius:4px;box-shadow:\n inset 3px 0 var(--m-accent);}`, [2]).length,
        1,
    );
});

test("allows separators, full borders, square edges, other sides and shadows", () => {
    for (const style of [
        "border-left: 3px solid var(--m-accent)",
        "border-radius:0 6px 6px 0; border-left:3px solid var(--m-accent)",
        "border-radius:0; border-left:3px solid var(--m-accent)",
    ])
        assert.deepEqual(check(`.a {${style}}`), []);
    for (const style of [
        "border: 3px solid var(--m-accent)",
        "border-left: 1px solid var(--m-accent)",
        "border-left: 4px solid transparent",
        "border-right: 3px solid var(--m-accent)",
        "box-shadow: inset -3px 0 var(--m-accent)",
        "box-shadow: inset 0 3px var(--m-accent)",
        "box-shadow: 3px 0 0 var(--m-accent)",
        "box-shadow: inset 3px 0 5px var(--m-accent)",
        "/* border-left: 4px solid var(--m-accent) */",
    ])
        assert.deepEqual(check(`.card {border-radius:8px; ${style}}`), [], style);
});

test("parses literal TSX style declarations without executing code or matching strings", () => {
    const source = `const label = 'borderLeft: 3px solid var(--m-accent)';
const card = <div style={{borderRadius: 6, borderLeft: '3px solid var(--m-accent)'}} />;
const other = {borderTopLeftRadius: '4px', boxShadow: 'inset 4px 0 var(--accent)'};`;
    assert.equal(scan("page.tsx", source, new Set([1, 2, 3])).length, 2);
    assert.deepEqual(scan("page.tsx", source, new Set([1])), []);
});

test("split border declarations need a visible style and color", () => {
    const base = ".a {border-radius: 6px; border-left-width: 3px;";
    assert.deepEqual(check(`${base}}`), []);
    assert.deepEqual(
        check(`${base} border-left-style: solid; border-left-color: transparent}`),
        [],
    );
    assert.equal(
        check(`${base} border-left-style:solid;\n border-left-color:var(--m-accent)}`, [2]).length,
        1,
    );
});

test("resolves stacked modifiers without inheriting descendant or element rules", () => {
    const base = ".card {border-radius:8px}";
    const accent = "{border-left:3px solid var(--m-accent)}";
    for (const selector of [".card_active:hover", ".card.selected:focus"]) {
        assert.equal(check(`${selector} ${accent} ${base}`).length, 1);
    }
    for (const selector of [".card__body", ".card .child", ".card > .child"]) {
        assert.deepEqual(check(`${base} ${selector} ${accent}`), []);
    }
    assert.deepEqual(
        check(`${base} .card_active {border-radius:0} .card_active:hover ${accent}`),
        [],
    );
});

test("merges repeated selectors within one scope but not across media blocks", () => {
    const base = ".card {border-radius:8px}";
    const accent = ".card {border-left:3px solid var(--m-accent)}";
    assert.equal(check(`@media print {${base} ${accent}}`).length, 1);
    assert.deepEqual(check(`@media print {${base}} @media screen {${accent}}`), []);
    assert.deepEqual(check(`${base} ${accent}\n.card_active {font-weight:600}`, [2]), []);
});
