import "./PageLoader.css";

export default function PageLoader() {
    return (
        <div className="page-loader" role="status" aria-label="Loading">
            <Mint />
        </div>
    );
}

function Mint() {
    return (
        <div className="mint">
            <span className="mint__coin" aria-hidden="true" />
            <span className="mint__star" />
            <span className="mint__star" />
            <span className="mint__star" />
        </div>
    );
}

// Keep the visual layer mounted after the loading status leaves the tree.
export function LoaderOverlay() {
    return (
        <div className="loader-overlay" aria-hidden="true">
            <Mint />
        </div>
    );
}
