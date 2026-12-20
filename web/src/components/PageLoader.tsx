import type { ReactNode } from "react";
import "./PageLoader.css";

export default function PageLoader({ children }: { children?: ReactNode }) {
    return (
        <div className="page-loader">
            <div className="mint" role="status" aria-label="Loading">
                <span className="mint__coin" aria-hidden="true" />
                <span className="mint__star" />
                <span className="mint__star" />
                <span className="mint__star" />
            </div>
            {children != null && <div className="page-loader__caption">{children}</div>}
        </div>
    );
}

export function TransactionLoader({ progress }: { progress: { loaded: number; total: number } }) {
    const percent = progress.total ? Math.round((progress.loaded / progress.total) * 100) : 0;
    return (
        <PageLoader>
            Calculating your budget…
            <div
                className="page-loader__progress"
                role="progressbar"
                aria-label="Loading transactions"
                aria-valuenow={percent}
            >
                Loading transactions · {percent}%
            </div>
        </PageLoader>
    );
}
