import { RuleBrowser } from "./RuleBrowser.jsx";
import { useRulesWorkspace } from "./useRulesWorkspace.js";
import { legacyRules } from "./workspaceSupport.js";
import { Tooltip } from "@mantine/core";
import { Sparkles, Plus, Play } from "@gravity-ui/icons";
import TransactionDateFilter from "../../components/TransactionDateFilter.jsx";
import Tab from "../../ui/Tab.jsx";
import InlineSelect from "../../ui/InlineSelect.jsx";
import { FTextInput } from "../../ui/fields.jsx";
import * as engine from "./model.js";
import type { Preview, Rule } from "./model.js";
import Tree from "./Tree.jsx";
import "./style.css";

export default function RulesWorkspace(props: Parameters<typeof useRulesWorkspace>[0]) {
    const { snapshot, active: pageActive = true, onLedgerChange } = props;
    const workspace = useRulesWorkspace(props);
    const {
        doc,
        setDoc,
        converted,
        setConverted,
        busy,
        error,
        setEditor,
        draft,
        edit,
        collapsed,
        setCollapsed,
        range,
        setRange,
        skipped,
        skip,
        setRun,
        run,
        compact,
        categories,
        category,
        accounts,
        transaction,
        options,
        waitingForAmounts,
        candidate,
        retry,
        test,
        review,
        task,
        ledgerUpdated,
        persist,
        openRun,
        matches,
        scoped,
        omitted,
        changes,
    } = workspace;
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
                <RuleBrowser workspace={workspace} legacy={legacy} />
            </div>
            {renderDraft()}
            {renderRun()}
        </div>
    );
}
