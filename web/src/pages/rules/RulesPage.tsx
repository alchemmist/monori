import { useEffect, useState } from "react";
import { api } from "../../api.js";
import type { Snapshot } from "../../types.js";
import PageLoader from "../../components/PageLoader.jsx";
import * as engine from "./model.js";
import type { Document } from "./model.js";

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
export type RuleContext = Pick<Snapshot, "accounts" | "groups" | "categories" | "transactions">;
export interface RulesProps {
    snapshot: RuleContext | null;
    active?: boolean;
    onTabsChange?: (open: boolean) => void;
    onLedgerChange?: () => void;
}

export default function RulesPage(props: RulesProps) {
    const [context, setContext] = useState<RuleContext>();
    const [loaded, setLoaded] = useState<{
        Workspace: typeof import("./RulesWorkspace.jsx").default;
        document: Document;
    }>();
    const [error, setError] = useState("");
    const cold = !props.snapshot;
    useEffect(() => {
        let active = true;
        void Promise.all([import("./RulesWorkspace.jsx"), engine.read()])
            .then(([module, document]) => {
                if (active) setLoaded({ Workspace: module.default, document });
            })
            .catch((e: unknown) => {
                if (active) setError(message(e));
            });
        return () => {
            active = false;
        };
    }, []);
    useEffect(() => {
        if (!cold) return;
        let active = true;
        void api
            .rulesContext()
            .then((data) => {
                if (active) setContext({ ...data, transactions: [] });
            })
            .catch((e: unknown) => {
                if (active) setError(message(e));
            });
        return () => {
            active = false;
        };
    }, [cold]);
    const snapshot = props.snapshot ?? context;
    if (!loaded || !snapshot) return error ? <p role="status">{error}</p> : <PageLoader />;
    const { Workspace, document } = loaded;
    return <Workspace {...props} snapshot={snapshot} initial={document} />;
}
