import { useStore } from "../store.js";
import PageLoader from "./PageLoader.jsx";

export default function AuthPending() {
    const error = useStore((state) => state.authError);
    const retry = useStore((state) => state.checkAuth);
    if (error == null) return <PageLoader />;
    return (
        <main>
            <p role="alert">{error}</p>
            <button onClick={() => void retry()}>Retry</button>
        </main>
    );
}
