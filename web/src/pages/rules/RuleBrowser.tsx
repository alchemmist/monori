import { legacyRules } from "./workspaceSupport.js";
import { tone, ruleName } from "./workspaceSupport.js";
import { Grip, Magnifier, TriangleExclamation } from "@gravity-ui/icons";
import InlineSelect from "../../ui/InlineSelect.jsx";
import RowMenu from "../../ui/RowMenu.jsx";
import { FTextInput } from "../../ui/fields.jsx";
import * as engine from "./model.js";
import Coverage, { Suggestions } from "./Coverage.jsx";
import Activity from "./Activity.jsx";
import { dragPriority } from "./reorder.js";

import type { Workspace } from "./useRulesWorkspace.js";
export function RuleBrowser({
    workspace,
    legacy,
}: {
    workspace: Workspace;
    legacy: ReturnType<typeof legacyRules>;
}) {
    const {
        doc,
        stats,
        revision,
        applied,
        preview,
        busy,
        error,
        begin,
        query,
        search,
        conflicts,
        filter,
        targets,
        setTargets,
        status,
        setStatus,
        tab,
        categories,
        category,
        options,
        details,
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
    } = workspace;
    const meter: React.CSSProperties & { "--ratio": string } = {
        "--ratio": stats ? coverage : "0%",
    };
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
    return (
        <>
            {renderMetrics()}{" "}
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
        </>
    );
}
