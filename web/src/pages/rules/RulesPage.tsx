import { useEffect, useState } from "react";
import { z } from "zod";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useMediaQuery } from "@mantine/hooks";
import { Tooltip } from "@mantine/core";
import { Sparkles, Grip, Plus, Play, Magnifier, TriangleExclamation } from "@gravity-ui/icons";
import { api } from "../../api.js";
import { useStore } from "../../store.js";
import { money } from "../../format.js";
import type { Snapshot } from "../../types.js";
import PageLoader from "../../components/PageLoader.jsx";
import TransactionDateFilter, { type DateRange } from "../../components/TransactionDateFilter.jsx";
import Tab from "../../ui/Tab.jsx";
import InlineSelect from "../../ui/InlineSelect.jsx";
import RowMenu from "../../ui/RowMenu.jsx";
import { FTextInput } from "../../ui/fields.jsx";
import * as engine from "./model.js";
import type { Document, Preview, Rule } from "./model.js";
import Coverage, { percent, Suggestions, opportunities } from "./Coverage.jsx";
import Tree from "./Tree.jsx";
import { dragPriority } from "./reorder.js";
import "./style.css";

const tone = (id: number): React.CSSProperties & { "--tone": string } => ({
    "--tone": `var(--m-chart-${(id % 12) + 1})`,
});
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
export default function RulesPage({
    snapshot,
    active: pageActive = true,
    onTabsChange,
}: {
    snapshot: Snapshot;
    active?: boolean;
    onTabsChange?: (open: boolean) => void;
}) {
    const [doc, setDoc] = useState<Document>();
    const [preview, setPreview] = useState<Preview>();
    const [history, setHistory] = useState<Awaited<ReturnType<typeof engine.activity>>>([]);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const location = useLocation();
    const [draft, edit] = useState<Rule | undefined>(() => {
        const state = z
            .object({ ruleIds: z.array(z.number()).min(1).max(32) })
            .safeParse(location.state);
        if (!state.success) return undefined;
        const selected = snapshot.transactions.filter((t) => state.data.ruleIds.includes(t.id));
        const texts = [...new Set(selected.map((t) => t.description.trim()))];
        if (!texts.length) return undefined;
        const rule = engine.newRule(
            selected[0]?.categoryId ?? snapshot.categories.find((c) => !c.archived)?.id ?? 0,
            texts[0]?.slice(0, 100),
        );
        rule.when = {
            mode: "any",
            nodes: texts.map((value) => ({ ...engine.blank(), op: "equals", value })),
        };
        return rule;
    });
    const [test, setTest] = useState<Preview>();
    const [range, setRange] = useState<DateRange>(null);
    const [skipped, skip] = useState<number[]>([]);
    const [confirmation, setRun] = useState<{
        preview: Preview;
        document: Document;
        ledger: Snapshot;
    }>();
    const run =
        confirmation && confirmation.document === doc && confirmation.ledger === snapshot
            ? confirmation.preview
            : undefined;
    const tabsOpen = Boolean(draft || run);
    useEffect(() => {
        onTabsChange?.(tabsOpen);
    }, [onTabsChange, tabsOpen]);
    const [query, search] = useState("");
    const [conflicts, filter] = useState(false);
    const [targets, setTargets] = useState<string[]>([]);
    const [status, setStatus] = useState("All statuses");
    const [params, setParams] = useSearchParams();
    const tab = pageActive ? (params.get("tab") ?? "All rules") : null;
    const navigate = useNavigate();
    const compact = useMediaQuery("(max-width: 1166px)");
    const categories = snapshot.categories.filter((c) => !c.archived);
    const names = new Map(snapshot.categories.map((c) => [c.id, c.name]));
    const category = (id: number | null) =>
        id === null ? "Uncategorized" : (names.get(id) ?? "Unavailable");
    const transactions = new Map(snapshot.transactions.map((t) => [t.id, t]));
    const options = snapshot.groups
        .map((g) => ({
            group: g.name,
            kind: g.kind,
            options: categories
                .filter((c) => c.groupId === g.id)
                .map((c) => ({ value: String(c.id), label: c.name })),
        }))
        .filter((g) => g.options.length);
    useEffect(() => {
        let active = true;
        void engine
            .read()
            .then(async (data) => {
                const p = await engine.preview(data);
                if (active) {
                    setDoc(data);
                    setPreview(p);
                }
            })
            .catch((e: unknown) => {
                if (active) setError(message(e));
            });
        return () => {
            active = false;
        };
    }, [snapshot]);
    useEffect(() => {
        setTest(undefined);
        if (!draft || !doc) return;
        let active = true;
        const timer = setTimeout(() => {
            const candidate = {
                ...draft,
                name: draft.name.trim() || "Preview",
                enabled: true,
                when: engine.amounts(draft.when, true),
            };
            if (!candidate.category || !engine.complete(candidate.when)) return;
            void engine
                .preview(engine.replace(doc, candidate))
                .then((p) => {
                    if (active) setTest(p);
                })
                .catch(() => {
                    if (active) setTest(undefined);
                });
        }, 300);
        return () => {
            active = false;
            clearTimeout(timer);
        };
    }, [doc, draft]);
    useEffect(() => {
        if (tab !== "Activity") return;
        let active = true;
        void engine
            .activity()
            .then((events) => {
                if (active) setHistory(events);
            })
            .catch((e: unknown) => {
                if (active) setError(message(e));
            });
        return () => {
            active = false;
        };
    }, [tab, doc]);
    if (!doc || !preview) return error !== "" ? <p role="status">{error}</p> : <PageLoader />;
    const rows = preview.rows.flatMap((x) => {
        const tx = transactions.get(x.id);
        return tx ? [{ ...x, tx }] : [];
    });
    const pending = rows.filter((x) => x.pending);
    const covered = rows.filter((x) => x.category !== null).length;
    const overlaps = rows.filter(
        (x) => new Set(x.hits.map((id) => doc.rules.find((r) => r.id === id)?.category)).size > 1,
    );
    const suggestions = opportunities(rows);
    const review = (text = "", id: number | null = null) =>
        edit(engine.newRule(id ?? categories[0]?.id ?? 0, text));
    const changeTab = (name: string) => {
        setParams(name === "All rules" ? {} : { tab: name });
        filter(false);
    };
    async function task(work: () => Promise<void>) {
        setBusy(true);
        setError("");
        try {
            await work();
        } catch (e) {
            setError(message(e));
        } finally {
            setBusy(false);
        }
    }
    const persist = (next: Document) =>
        void task(async () => {
            const reorder =
                next.rules.length === doc.rules.length &&
                next.rules.every((r) => doc.rules.includes(r));
            setRun(undefined);
            if (reorder) setDoc(next);
            const saved = await engine.save(next).catch((e: unknown) => {
                if (reorder) setDoc(doc);
                throw e;
            });
            setDoc(saved);
            if (!reorder) edit(undefined);
            setPreview(await engine.preview(saved));
        });
    const move = (from: number, to: number) => {
        const rules = doc.rules.slice();
        rules.splice(to, 0, ...rules.splice(from, 1));
        persist({ ...doc, rules });
    };
    const show = () =>
        void task(async () => {
            const fresh = await engine.preview(doc);
            setPreview(fresh);
            const ids = fresh.rows.filter((x) => x.category === null).map((x) => x.id);
            if (!ids.length) return;
            if (ids.length > 10000) throw new Error("Transaction links support up to 10,000 rows.");
            const { link } = await api.createTransactionLink(ids);
            void navigate(
                `/transactions?selection=${encodeURIComponent(link)}${ids.length === 1 ? `&q=%23${ids[0]}` : ""}`,
            );
        });
    const openRun = () =>
        void task(async () => {
            const p = await engine.preview(doc);
            setPreview(p);
            setRange(null);
            skip([]);
            setRun({ preview: p, document: doc, ledger: snapshot });
        });
    const matches =
        test?.rows.filter((x) => draft !== undefined && x.hits.includes(draft.id)) ?? [];
    const scoped =
        run?.rows.filter((x) => {
            if (!x.pending) return false;
            const date = transactions.get(x.id)?.date.slice(0, 10);
            return !range || date === undefined || (date >= range[0] && date <= range[1]);
        }) ?? [];
    const omitted = new Set(skipped);
    const changes = scoped.filter((x) => !omitted.has(x.id));
    const meter: React.CSSProperties & { "--ratio": string } = {
        "--ratio": percent(covered, rows.length),
    };
    const list = (items: Preview["rows"], selectable = false) => (
        <>
            {items.map((x) => {
                const t = transactions.get(x.id);
                return t ? (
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
                            {t.date.slice(0, 10)} · {money(t.amount)}
                        </p>
                        {category(t.categoryId)} → <strong>{category(x.category)}</strong>
                        {x.comment && x.pending && <p>Comment: {x.comment}</p>}
                        {!x.pending && <small> · Protected</small>}
                    </div>
                ) : null;
            })}
        </>
    );
    const legacy = categories
        .filter((c) => snapshot.groups.some((g) => g.id === c.groupId && g.kind !== "goal"))
        .sort((a, b) => a.sort - b.sort || a.id - b.id)
        .map((c): [number, string[]] => [
            c.id,
            c.keywords
                .split("|")
                .map((w) => w.trim().toLowerCase())
                .filter(Boolean),
        ])
        .filter(([, words]) => words.length > 0);
    const visible = doc.rules.filter(
        (r) =>
            (!targets.length || targets.includes(String(r.category))) &&
            (!conflicts || overlaps.some((x) => x.hits.includes(r.id))) &&
            (status === "All statuses" || r.enabled === (status === "Active")) &&
            [r.name, category(r.category), engine.summary(r.when)]
                .join(" ")
                .toLowerCase()
                .includes(query.toLowerCase()),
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
                                        await engine.convert(doc.revision, legacy);
                                        const failure = await useStore.getState().load();
                                        if (failure != null && failure !== "")
                                            throw new Error(failure);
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
                        Category coverage<strong>{percent(covered, rows.length)}</strong>
                        <small>
                            {covered} of {rows.length} transactions
                        </small>
                        <span className="meter" style={meter} />
                    </button>
                    <button disabled={busy} onClick={openRun}>
                        Ready to apply<strong>{pending.length}</strong>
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
                        Conflicts<strong>{overlaps.length}</strong>
                        <small>resolved by priority</small>
                    </button>
                </div>
                <div className="tabs">
                    {["All rules", "Coverage", "Suggestions", "Activity"].map((t) => (
                        <button
                            key={t}
                            className={tab === t ? "chosen" : ""}
                            onClick={() => changeTab(t)}
                        >
                            {t}
                            {t === "Suggestions" && <em>{suggestions.length}</em>}
                        </button>
                    ))}
                </div>
                {tab === "Activity" ? (
                    <>
                        {history.map((event, i) => (
                            <div className="item flex log-entry" key={event.id}>
                                <b>
                                    {event.kind === "rules.saved"
                                        ? `Saved ${event.count} rules`
                                        : event.kind === "rules.undone"
                                          ? `Undid ${event.count} changes`
                                          : `Updated ${event.count} transactions`}
                                </b>
                                <i />
                                <small>{new Date(event.at).toLocaleString()}</small>
                                {i === 0 && event.kind === "rules.applied" && (
                                    <button
                                        disabled={busy}
                                        onClick={() =>
                                            void task(async () => {
                                                await engine.undo(event.id);
                                                setHistory(await engine.activity());
                                                const failure = await useStore.getState().load();
                                                if (failure != null && failure !== "")
                                                    throw new Error(failure);
                                            })
                                        }
                                    >
                                        Undo run
                                    </button>
                                )}
                            </div>
                        ))}
                        {!history.length && <p>No rule activity yet.</p>}
                    </>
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
                            const start = () => edit({ ...r, when: engine.amounts(r.when, false) });
                            const count = rows.filter((x) => x.hits.includes(r.id)).length;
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
                                        {overlaps.some((x) => x.hits.includes(r.id)) && (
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
                                                        edit({
                                                            ...r,
                                                            id: crypto.randomUUID(),
                                                            name: r.name + " copy",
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
                                                    action: () => {
                                                        if (
                                                            !busy &&
                                                            window.confirm(
                                                                `Delete ${r.name}? Existing assignments will stay.`,
                                                            )
                                                        )
                                                            persist({
                                                                ...doc,
                                                                rules: doc.rules.filter(
                                                                    (x) => x !== r,
                                                                ),
                                                            });
                                                    },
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
                                        Keywords still categorize incoming transactions after rules
                                        are checked. Converting moves them out of Categories without
                                        changing past transactions.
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
                        {!visible.length && !legacy.length && (
                            <p>
                                {doc.rules.length
                                    ? "No matching rules."
                                    : categories.length
                                      ? "Create your first rule to categorize incoming transactions."
                                      : "Create a category before adding rules."}
                            </p>
                        )}
                    </>
                )}
            </div>
            {draft && (
                <Tab
                    title={doc.rules.some((x) => x.id === draft.id) ? "Edit rule" : "New rule"}
                    width={compact ? undefined : 36}
                    persistKey="rule-editor"
                    onClose={() => edit(undefined)}
                    footer={
                        <>
                            {error && <small role="alert">{error}</small>}
                            <button
                                data-enter-submit
                                disabled={!test || !draft.name.trim() || busy}
                                className="primary"
                                onClick={() =>
                                    persist(
                                        engine.replace(doc, {
                                            ...draft,
                                            when: engine.amounts(draft.when, true),
                                        }),
                                    )
                                }
                            >
                                Save rule
                            </button>
                        </>
                    }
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
                            <h4>When</h4>
                            <Tree
                                group={draft.when}
                                accounts={snapshot.accounts}
                                set={(when) => edit({ ...draft, when })}
                            />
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
                                Only transactions with a compatible sign match. Saving does not
                                change history.
                            </p>
                        </section>
                        <section className="preview">
                            <h3>Live preview</h3>
                            <p>
                                {test
                                    ? `${matches.length} matches · ${matches.filter((x) => x.hits[0] === draft.id).length} won by this rule`
                                    : "Complete the conditions to preview."}
                            </p>
                            {list(matches)}
                        </section>
                    </div>
                </Tab>
            )}
            {run && (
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
                                    !changes.length ||
                                    busy ||
                                    changes.some((x) => !transactions.has(x.id))
                                }
                                onClick={() =>
                                    void task(async () => {
                                        await engine.apply(
                                            run.token,
                                            changes.map((x) => x.id),
                                        );
                                        setRun(undefined);
                                        setTest(undefined);
                                        const failure = await useStore.getState().load();
                                        if (failure != null && failure !== "")
                                            throw new Error(failure);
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
                            latestDate={snapshot.transactions.at(-1)?.date.slice(0, 10)}
                        />
                        <p>
                            {changes.length} selected · {scoped.length} eligible
                        </p>
                        {list(scoped, true)}
                    </section>
                </Tab>
            )}
        </div>
    );
}
