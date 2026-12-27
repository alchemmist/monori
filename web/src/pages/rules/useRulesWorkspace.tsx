import { categoryOptions } from "./workspaceSupport.js";
import { message, ruleName, awaitingAmounts, selectedTab } from "./workspaceSupport.js";
import { useEffect, useEffectEvent, useMemo, useState } from "react";
import { z } from "zod";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useMediaQuery } from "@mantine/hooks";
import { api } from "../../api.js";
import { ensureKernelReady } from "../../engine/kernel.js";
import type { RuleContext, RulesProps } from "./RulesPage.jsx";
import { type DateRange } from "../../components/TransactionDateFilter.jsx";
import * as engine from "./model.js";
import type { Document, Preview, Rule } from "./model.js";
import { percent } from "./Coverage.jsx";

export function useRulesWorkspace({
    snapshot,
    active: pageActive = true,
    onTabsChange,
    onLedgerChange,
    initial,
}: RulesProps & { snapshot: RuleContext; initial: Document }) {
    const [doc, setDoc] = useState(initial);
    const [stats, setStats] = useState<engine.Summary>();
    const [revision, refresh] = useState(0);
    const [applied, setApplied] = useState<number>();
    const [converted, setConverted] = useState(false);
    const [preview, setPreview] = useState<Preview>();
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const location = useLocation();
    const navigate = useNavigate();
    const [editor, setEditor] = useState<{ draft: Rule; dirty: boolean }>();
    const draft = editor?.draft;
    const edit = (draft: Rule) => setEditor({ draft, dirty: true });
    const [collapsed, setCollapsed] = useState(false);
    const begin = (rule: Rule) => {
        if (editor?.draft.id !== rule.id) {
            if (editor?.dirty === true && !window.confirm("Discard unsaved rule changes?")) return;
            setEditor({ draft: rule, dirty: false });
        }
        setCollapsed(false);
    };
    const beginSelection = useEffectEvent(begin);
    useEffect(() => {
        if (!pageActive) return;
        const state = z
            .object({ ruleIds: z.array(z.number()).min(1).max(32) })
            .safeParse(location.state);
        if (!state.success) return;
        // Consume this request once, even if the docked workspace survives navigation.
        void navigate(location, { replace: true, state: null });
        const selected = snapshot.transactions.filter((t) => state.data.ruleIds.includes(t.id));
        const texts = [...new Set(selected.map((t) => t.description.trim()))];
        if (!texts.length) return;
        const rule = engine.newRule(
            selected[0]?.categoryId ?? snapshot.categories.find((c) => !c.archived)?.id ?? 0,
            ruleName(texts[0]!),
        );
        rule.when = {
            mode: "any",
            nodes: texts.map((value) => ({ ...engine.blank(), op: "equals", value })),
        };
        beginSelection(rule);
    }, [location, navigate, pageActive, snapshot]);
    const [range, setRange] = useState<DateRange>(null);
    const [skipped, skip] = useState<number[]>([]);
    const [confirmation, setRun] = useState<{
        preview: Preview;
        document: Document;
        ledger: RuleContext;
    }>();
    const currentRun = () => {
        const run =
            confirmation && confirmation.document === doc && confirmation.ledger === snapshot
                ? confirmation.preview
                : undefined;
        const tabsOpen = Boolean(draft || run);
        return { run, tabsOpen };
    };
    const { run, tabsOpen } = currentRun();
    useEffect(() => {
        onTabsChange?.(tabsOpen);
    }, [onTabsChange, tabsOpen]);
    const [query, search] = useState("");
    const [conflicts, filter] = useState(false);
    const [targets, setTargets] = useState<string[]>([]);
    const [status, setStatus] = useState("All statuses");
    const [params, setParams] = useSearchParams();
    const tab = selectedTab(pageActive, params);
    const compact = useMediaQuery("(max-width: 1166px)");
    const categories = snapshot.categories.filter((c) => !c.archived);
    const names = new Map(snapshot.categories.map((c) => [c.id, c.name]));
    const category = (id: number | null) =>
        id === null ? "Uncategorized" : (names.get(id) ?? "Unavailable");
    const accounts = new Map(snapshot.accounts.map((a) => [a.id, a]));
    const transaction = (row: Preview["rows"][number]) =>
        row.tx
            ? {
                  ...row.tx,
                  id: row.id,
                  categoryId: row.tx.category_id,
                  accountId: row.tx.account_id,
              }
            : snapshot.transactions.find((t) => t.id === row.id);
    const options = categoryOptions(snapshot, categories);
    const details = tab === "Coverage" || tab === "Suggestions";
    useEffect(() => {
        let active = true;
        setStats(undefined);
        void engine
            .stats()
            .then((value) => {
                if (active) setStats(value);
            })
            .catch((e: unknown) => {
                if (active) setError(message(e));
            });
        return () => {
            active = false;
        };
    }, [doc.revision, revision]);
    useEffect(() => {
        setPreview(undefined);
        if (!details) return;
        let active = true;
        void engine
            .preview(doc)
            .then((value) => {
                if (active) setPreview(value);
            })
            .catch((e: unknown) => {
                if (active) setError(message(e));
            });
        return () => {
            active = false;
        };
    }, [details, doc, revision]);
    const [amountsReady, setAmountsReady] = useState(false);
    const waitingForAmounts = awaitingAmounts(draft, amountsReady);
    useEffect(() => {
        if (waitingForAmounts)
            void ensureKernelReady()
                .then(() => setAmountsReady(true))
                .catch((e: unknown) => setError(message(e)));
    }, [waitingForAmounts]);
    const candidate = useMemo(() => {
        if (!draft || !draft.category || waitingForAmounts) return;
        const when = engine.amounts(draft.when, true);
        if (!engine.complete(when)) return;
        return engine.replace(doc, {
            ...draft,
            name: draft.name.trim() ? draft.name : "Preview",
            when,
        });
    }, [doc, draft, waitingForAmounts]);
    const [trial, setTrial] = useState<{ document: Document; preview?: Preview; error?: string }>();
    const [attempt, retry] = useState(0);
    // A blur may commit an edit on the way to Save. Only accept that exact document.
    const test = trial?.document === candidate ? trial : undefined;
    useEffect(() => {
        setTrial(undefined);
        if (!candidate) return;
        let active = true;
        const timer = setTimeout(() => {
            void engine
                .preview(candidate)
                .then((preview) => {
                    if (active) setTrial({ preview, document: candidate });
                })
                .catch((e: unknown) => {
                    if (active) setTrial({ error: message(e), document: candidate });
                });
        }, 300);
        return () => {
            active = false;
            clearTimeout(timer);
        };
    }, [candidate, revision, snapshot, attempt]);
    const rows = (preview?.rows ?? []).flatMap((x) => {
        const tx = transaction(x);
        return tx ? [{ ...x, tx }] : [];
    });
    const coverage = stats ? percent(stats.covered, stats.total) : "—";
    const review = (text = "", id: number | null = null) =>
        begin(engine.newRule(id ?? categories[0]?.id ?? 0, text));
    const changeTab = (name: string) => {
        setParams(name === "All rules" ? {} : { tab: name });
        filter(false);
    };
    async function task(work: () => Promise<void>) {
        setBusy(true);
        setApplied(undefined);
        setError("");
        try {
            await work();
        } catch (e) {
            setError(message(e));
        } finally {
            setBusy(false);
        }
    }
    function ledgerUpdated(count: number) {
        setApplied(count);
        refresh((v) => v + 1);
        onLedgerChange?.();
    }
    const persist = (next: Document, closeDraft?: Rule) =>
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
            setEditor((current) => {
                if (!current || current.draft === closeDraft) return undefined;
                // A list toggle can affect the open rule; it must not overwrite edits.
                const stored = saved.rules.find((r) => r.id === current.draft.id);
                return stored && stored.enabled !== current.draft.enabled
                    ? { ...current, draft: { ...current.draft, enabled: stored.enabled } }
                    : current;
            });
        });
    const move = (from: number, to: number) => {
        if (from === to) return;
        const rules = doc.rules.slice();
        rules.splice(to, 0, ...rules.splice(from, 1));
        persist({ ...doc, rules });
    };
    const remove = (rule: Rule) => {
        const open = draft?.id === rule.id ? draft : undefined;
        const discard = open ? " and discard its open draft" : "";
        if (
            busy ||
            !window.confirm(`Delete ${rule.name}${discard}? Existing assignments will stay.`)
        )
            return;
        persist({ ...doc, rules: doc.rules.filter((r) => r !== rule) }, open);
    };
    const show = () =>
        void task(async () => {
            const fresh = await engine.preview(doc);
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
            const p = await engine.preview(doc, "pending");
            setRange(null);
            skip([]);
            setRun({ preview: p, document: doc, ledger: snapshot });
        });
    const previewRows = () => {
        const matches =
            test?.preview?.rows.filter((x) => draft !== undefined && x.hits.includes(draft.id)) ??
            [];
        const scoped =
            run?.rows.filter((x) => {
                if (!x.pending) return false;
                const date = transaction(x)?.date.slice(0, 10);
                return !range || date === undefined || (date >= range[0] && date <= range[1]);
            }) ?? [];
        const omitted = new Set(skipped);
        const changes = scoped.filter((x) => !omitted.has(x.id));
        return { matches, scoped, omitted, changes };
    };
    const { matches, scoped, omitted, changes } = previewRows();
    return {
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
    };
}
export type Workspace = ReturnType<typeof useRulesWorkspace>;
