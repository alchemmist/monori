import { useEffect, useState } from "react";
import { activity } from "./model.js";

type History = Awaited<ReturnType<typeof activity>> | { error: string };

// The workspace remounts this tab on a committed document or ledger change.
export default function Activity({
    busy,
    onUndo,
}: {
    busy: boolean;
    onUndo: (id: number) => void;
}) {
    const [history, setHistory] = useState<History>();
    useEffect(() => {
        if (history) return;
        let active = true;
        void activity()
            .then((events) => {
                if (active) setHistory(events);
            })
            .catch((e: unknown) => {
                if (active) setHistory({ error: e instanceof Error ? e.message : String(e) });
            });
        return () => {
            active = false;
        };
    }, [history]);
    if (!history) return <p role="status">Loading activity…</p>;
    if ("error" in history)
        return (
            <div className="flex">
                <p role="alert">
                    Could not load activity: <span>{history.error}</span>
                </p>
                <button onClick={() => setHistory(undefined)}>Retry activity</button>
            </div>
        );
    if (!history.length) return <p>No rule activity yet.</p>;
    return history.map((event, i) => (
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
                <button disabled={busy} onClick={() => onUndo(event.id)}>
                    Undo run
                </button>
            )}
        </div>
    ));
}
