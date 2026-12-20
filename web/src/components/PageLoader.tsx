import "./PageLoader.css";

export default function PageLoader() {
    return (
        <div className="page-loader">
            <div className="mint" role="status" aria-label="Loading">
                <span className="mint__coin" aria-hidden="true" />
                <span className="mint__star" />
                <span className="mint__star" />
                <span className="mint__star" />
            </div>
        </div>
    );
}
