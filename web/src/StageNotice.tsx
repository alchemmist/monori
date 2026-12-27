export function StageNotice({ host, demo }: { host: string; demo: boolean }) {
    if (demo) return null;
    if (host === "prestable.monori.alchemmist.xyz") {
        return (
            <aside className="stage-notice stage-notice_real" aria-label="Prestable">
                <strong>Prestable</strong> · Edits change your real Monori data.
            </aside>
        );
    }
    if (host === "dev.monori.alchemmist.xyz") {
        return (
            <aside className="stage-notice" aria-label="Development">
                <strong>Dev</strong> · Use synthetic data only.
            </aside>
        );
    }
    return null;
}
