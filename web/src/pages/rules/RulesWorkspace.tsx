import { useRulesWorkspace } from "./useRulesWorkspace.js";
import { legacyRules } from "./workspaceSupport.js";
import { tone, ruleName } from "./workspaceSupport.js";
import { Tooltip } from "@mantine/core";
import { Sparkles, Grip, Plus, Play, Magnifier, TriangleExclamation } from "@gravity-ui/icons";
import TransactionDateFilter from "../../components/TransactionDateFilter.jsx";
import Tab from "../../ui/Tab.jsx";
import InlineSelect from "../../ui/InlineSelect.jsx";
import RowMenu from "../../ui/RowMenu.jsx";
import { FTextInput } from "../../ui/fields.jsx";
import * as engine from "./model.js";
import type { Preview, Rule } from "./model.js";
import Coverage, { Suggestions } from "./Coverage.jsx";
import Activity from "./Activity.jsx";
import Tree from "./Tree.jsx";
import { dragPriority } from "./reorder.js";
import "./style.css";

export default function RulesWorkspace(props: Parameters<typeof useRulesWorkspace>[0]) {
    const { snapshot, active: pageActive = true, onLedgerChange } = props;
    const workspace = useRulesWorkspace(props);
    const {
        doc,
        setDoc,
        stats,
        revision,
        applied,
        converted,
        setConverted,
        preview,
        busy,
        error,
        setEditor,
        draft,
        edit,
        collapsed,
        setCollapsed,
        begin,
        range,
        setRange,
        skipped,
        skip,
        setRun,
        run,
        query,
        search,
        conflicts,
        filter,
        targets,
        setTargets,
        status,
        setStatus,
        tab,
        compact,
        categories,
        category,
        accounts,
        transaction,
        options,
        details,
        waitingForAmounts,
        candidate,
        retry,
        test,
        rows,
        coverage,
        review,
        changeTab,
        task,
        ledgerUpdated,
        persist,
        move,
        remove,
        show,
        openRun,
        matches,
        scoped,
        omitted,
        changes,
    } = workspace;
    const meter: React.CSSProperties & { "--ratio": string } = {
        "--ratio": stats ? coverage : "0%",
    };
    const list = (items: Preview["rows"], selectable = false) => (
        <>
            {items.map((x) => {
                const t = transaction(x);
                if (!t) return null;
                const account = accounts.get(t.accountId);
                return (
                    <div className="diff" key={x.id}>
                        {selectable && (
                            <input
                                type="checkbox"
                                aria-label={`Apply to transaction ${t.id}`}
                                checked={!omitted.has(x.id)}
                                onChange={(e) =>
                                    skip(
                                        e.target.checked
                                            ? skipped.filter((v) => v !== x.id)
                                            : [...skipped, x.id],
                                    )
                                }
                            />
                        )}
                        <b>{t.description || `#${x.id}`}</b>
                        <p>
                            {t.date.slice(0, 10)} · {account?.name ?? `Account #${t.accountId}`} ·{" "}
                            {engine.previewAmount(t.amount, t.currency ?? account?.currency ?? "—")}
                        </p>
                        {category(t.categoryId)} → <strong>{category(x.category)}</strong>
                        {x.comment && x.pending && <p>Comment: {x.comment}</p>}
                        {!x.pending && <small> · Protected</small>}
                    </div>
                );
            })}
        </>
    );
    const legacy = legacyRules(snapshot, categories, converted);
    const visible = doc.rules.filter(
        (r) =>
            (!targets.length || targets.includes(String(r.category))) &&
            (!conflicts || stats?.conflicting.includes(r.id) === true) &&
            (status === "All statuses" || r.enabled === (status === "Active")) &&
            [r.name, category(r.category), engine.summary(r.when)]
                .join(" ")
                .toLowerCase()
                .includes(query.toLowerCase()),
    );
    const renderMetrics = () => (
        <>
            {applied != null && (
                <p role="status">
                    Updated {applied} {applied === 1 ? "transaction" : "transactions"}
                </p>
            )}
            <div className="metrics">
                <button
                    onClick={() => {
                        changeTab("All rules");
                        setStatus("Active");
                    }}
                >
                    Active rules<strong>{doc.rules.filter((r) => r.enabled).length}</strong>
                    <small>of {doc.rules.length} rules</small>
                </button>
                <button onClick={() => changeTab("Coverage")}>
                    Category coverage<strong>{coverage}</strong>
                    <small>
                        {stats ? `${stats.covered} of ${stats.total} transactions` : "Transactions"}
                    </small>
                    <span className="meter" style={meter} />
                </button>
                <button disabled={busy} onClick={openRun}>
                    Ready to apply<strong>{stats?.pending ?? "—"}</strong>
                    <small>unassigned transactions</small>
                </button>
                <button
                    onClick={() => {
                        changeTab("All rules");
                        filter(true);
                        search("");
                        setStatus("All statuses");
                        setTargets([]);
                    }}
                >
                    Conflicts<strong>{stats?.conflicts ?? "—"}</strong>
                    <small>resolved by priority</small>
                </button>
            </div>
        </>
    );
    const renderEmptyRules = () =>
        !visible.length &&
        !legacy.length && (
            <p>
                {doc.rules.length
                    ? "No matching rules."
                    : categories.length
                      ? "Create your first rule to categorize incoming transactions."
                      : "Create a category before adding rules."}
            </p>
        );
    const renderRuleTab = () =>
        tab === "Activity" ? (
            <Activity
                key={`${doc.revision}:${revision}`}
                busy={busy}
                onUndo={(id) =>
                    void task(async () => {
                        const result = await engine.undo(id);
                        ledgerUpdated(result.updated);
                    })
                }
            />
        ) : details && !preview ? (
            error ? null : (
                <p role="status">Calculating coverage…</p>
            )
        ) : tab === "Coverage" ? (
            <Coverage {...{ rows, review, show, category, busy }} />
        ) : tab === "Suggestions" ? (
            <Suggestions {...{ rows, review }} />
        ) : (
            <>
                {(doc.rules.length > 0 || !legacy.length) && (
                    <>
                        {" "}
                        <div className="tools flex wrap">
                            <FTextInput
                                className="search"
                                leftSection={<Magnifier />}
                                placeholder="Search rules…"
                                value={query}
                                onChange={(e) => search(e.currentTarget.value)}
                            />
                            <InlineSelect
                                data={["All statuses", "Active", "Paused"]}
                                value={status}
                                onChange={setStatus}
                            />
                            <InlineSelect
                                data={[{ value: "", label: "All categories" }, ...options]}
                                multiple
                                resetValue=""
                                value={targets}
                                onChange={setTargets}
                            />
                            <button
                                className="conflict-filter"
                                aria-pressed={conflicts}
                                onClick={() => filter(!conflicts)}
                            >
                                <TriangleExclamation />
                                Conflicts
                            </button>
                            <i />
                            <small>First matching rule wins</small>
                        </div>
                        <div className="grid headings">
                            <span>#</span>
                            <span>Rule</span>
                            <span>Category</span>
                            <span>Matches</span>
                            <span>Status</span>
                        </div>
                    </>
                )}
                {visible.map((r) => {
                    const index = doc.rules.indexOf(r);
                    const start = () => begin({ ...r, when: engine.amounts(r.when, false) });
                    const count = stats ? (stats.counts[r.id] ?? 0) : "—";
                    return (
                        <div
                            className={`grid item ${r.enabled ? "" : "paused"}`}
                            data-priority={index}
                            key={r.id}
                        >
                            <span
                                className="handle"
                                onPointerDown={(e) => {
                                    if (!busy && visible.length === doc.rules.length)
                                        dragPriority(e, move);
                                }}
                            >
                                <Grip />
                                {index + 1}
                            </span>
                            <div className="desc">
                                <button className="name" onClick={start}>
                                    {r.name}
                                </button>
                                <small>{engine.summary(r.when)}</small>
                            </div>
                            <div className="outputs">
                                <span className="chip" style={tone(r.category)}>
                                    {category(r.category)}
                                </span>
                            </div>
                            <span className="flex">
                                {count}
                                {stats?.conflicting.includes(r.id) === true && (
                                    <TriangleExclamation className="warn" />
                                )}
                            </span>
                            <div className="controls flex">
                                <button
                                    role="switch"
                                    aria-label={r.name}
                                    aria-checked={r.enabled}
                                    disabled={busy}
                                    onClick={() =>
                                        persist(
                                            engine.replace(doc, {
                                                ...r,
                                                enabled: !r.enabled,
                                            }),
                                        )
                                    }
                                />
                                <RowMenu
                                    items={[
                                        { text: "Edit rule", action: start },
                                        {
                                            text: "Duplicate",
                                            action: () =>
                                                begin({
                                                    ...r,
                                                    id: crypto.randomUUID(),
                                                    name: ruleName(r.name, " copy"),
                                                    when: engine.amounts(r.when, false),
                                                }),
                                        },
                                        {
                                            text: "Move to top",
                                            action: () => {
                                                if (!busy) move(index, 0);
                                            },
                                        },
                                        {
                                            text: "Delete",
                                            theme: "danger",
                                            action: () => remove(r),
                                        },
                                    ]}
                                />
                            </div>
                        </div>
                    );
                })}
                {legacy.length > 0 && (
                    <section className="keyword-list" aria-label="Category keywords">
                        <div className="keyword-intro">
                            <h3>Category keywords</h3>
                            <p>
                                Keywords still categorize incoming transactions after rules are
                                checked. Converting moves them out of Categories without changing
                                past transactions.
                            </p>
                        </div>
                        {legacy.map(([id, words]) => (
                            <div key={id} className="keyword-row">
                                <strong>{category(id)}</strong>
                                <div className="flex wrap">
                                    {words.map((word, index) => (
                                        <span key={index}>{word}</span>
                                    ))}
                                </div>
                            </div>
                        ))}
                    </section>
                )}
                {renderEmptyRules()}
            </>
        );
    const renderEditorActions = (draft: Rule) => (
        <>
            <>
                {error && <small role="alert">{error}</small>}
                <button
                    data-enter-submit
                    disabled={!test?.preview || !draft.name.trim() || busy}
                    className="primary"
                    onClick={() => {
                        if (test?.preview) persist(test.document, draft);
                    }}
                >
                    Save rule
                </button>
            </>
        </>
    );
    const renderDraft = () =>
        draft && (
            <Tab
                title={doc.rules.some((x) => x.id === draft.id) ? "Edit rule" : "New rule"}
                {...(compact ? {} : { width: 36 })}
                persistKey="rule-editor"
                key={draft.id}
                collapse={{ collapsed, onChange: setCollapsed }}
                onClose={() => setEditor(undefined)}
                footer={renderEditorActions(draft)}
            >
                <div className="split">
                    <section>
                        <h4>Rule name</h4>
                        <FTextInput
                            placeholder="Rule name"
                            maxLength={100}
                            value={draft.name}
                            onChange={(e) => edit({ ...draft, name: e.currentTarget.value })}
                        />
                        {!draft.enabled && (
                            <p>
                                This rule will be saved paused. Enable it in the list to match
                                transactions.
                            </p>
                        )}
                        <h4>When</h4>
                        {!waitingForAmounts && (
                            <Tree
                                group={draft.when}
                                accounts={snapshot.accounts}
                                set={(when) => edit({ ...draft, when })}
                            />
                        )}
                        <h4>Set comment if empty</h4>
                        <FTextInput
                            placeholder="Optional comment"
                            maxLength={256}
                            value={draft.comment}
                            onChange={(e) => edit({ ...draft, comment: e.currentTarget.value })}
                        />
                        <h4>Set category</h4>
                        <InlineSelect
                            data={options}
                            value={String(draft.category)}
                            onChange={(v) => edit({ ...draft, category: Number(v) })}
                        />
                        <p>
                            Only transactions with a compatible sign match. Saving does not change
                            history.
                        </p>
                    </section>
                    <section className="preview">
                        <h3>Live preview</h3>
                        {test?.error != null ? (
                            <>
                                <p role="alert">{test.error}</p>
                                <button onClick={() => retry((v) => v + 1)}>Retry preview</button>
                            </>
                        ) : (
                            <p>
                                {test?.preview
                                    ? `${matches.length} matches · ${matches.filter((x) => x.hits[0] === draft.id).length} won by this rule`
                                    : candidate
                                      ? "Calculating preview…"
                                      : "Complete the conditions to preview."}
                            </p>
                        )}
                        {list(matches)}
                    </section>
                </div>
            </Tab>
        );
    const renderRun = () =>
        run && (
            <Tab
                title="Run rules"
                persistKey="rule-run"
                onClose={() => setRun(undefined)}
                footer={
                    <>
                        {error && <small role="alert">{error}</small>}
                        <button
                            className="primary"
                            disabled={
                                !changes.length || busy || changes.some((x) => !transaction(x))
                            }
                            onClick={() =>
                                void task(async () => {
                                    const result = await engine.apply(
                                        run.token,
                                        changes.map((x) => x.id),
                                    );
                                    setRun(undefined);
                                    ledgerUpdated(result.updated);
                                })
                            }
                        >
                            Apply {changes.length} {changes.length === 1 ? "change" : "changes"}
                        </button>
                    </>
                }
            >
                <section>
                    <p>
                        Only unassigned transactions will change. Existing assignments are
                        protected.
                    </p>
                    <TransactionDateFilter
                        value={range}
                        onChange={setRange}
                        latestDate={run.rows.reduce<string | undefined>((latest, item) => {
                            const date = transaction(item)?.date.slice(0, 10);
                            return date !== undefined && (latest === undefined || date > latest)
                                ? date
                                : latest;
                        }, undefined)}
                    />
                    <p>
                        {changes.length} selected · {scoped.length} eligible
                    </p>
                    {list(scoped, true)}
                </section>
            </Tab>
        );

    return (
        <div className="rule-page">
            <div className="rule-body" hidden={!pageActive}>
                <header>
                    <h1 className="page-title">Rules</h1>
                    <i />
                    {legacy.length > 0 && (
                        <Tooltip
                            multiline
                            w={290}
                            withArrow
                            events={{ hover: true, focus: true, touch: false }}
                            label="Moves each category’s keywords into an editable rule, preserving their order. Clears the original keyword fields. Existing transactions stay unchanged."
                        >
                            <button
                                className="primary convert-keywords"
                                disabled={busy}
                                onClick={() =>
                                    void task(async () => {
                                        setDoc(await engine.convert(doc.revision, legacy));
                                        setConverted(true);
                                        onLedgerChange?.();
                                    })
                                }
                            >
                                <Sparkles /> Convert keywords to rules
                            </button>
                        </Tooltip>
                    )}
                    <button disabled={busy} onClick={openRun}>
                        <Play />
                        Run rules
                    </button>
                    <button
                        className={legacy.length ? undefined : "primary"}
                        disabled={busy || !categories.length}
                        onClick={() => review()}
                    >
                        <Plus />
                        New rule
                    </button>
                </header>
                {error && <p role="alert">{error}</p>}
                {renderMetrics()}
                <div className="tabs">
                    {["All rules", "Coverage", "Suggestions", "Activity"].map((t) => (
                        <button
                            key={t}
                            className={tab === t ? "chosen" : ""}
                            onClick={() => changeTab(t)}
                        >
                            {t}
                            {t === "Suggestions" && <em>{stats?.suggestions ?? "—"}</em>}
                        </button>
                    ))}
                </div>
                {renderRuleTab()}
            </div>
            {renderDraft()}
            {renderRun()}
        </div>
    );
}
