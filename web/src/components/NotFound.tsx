import { Link, useLocation } from "react-router-dom";
import "./not-found.css";

export default function NotFound() {
    const { pathname } = useLocation();
    const isDemo = pathname === "/demo" || pathname.startsWith("/demo/");
    const budgetPath = isDemo ? "/demo/budget" : "/budget";

    return (
        <main className="not-found">
            <Link className="not-found__brand" to={budgetPath} replace aria-label="Go to Budget">
                もの<span>り</span>
            </Link>
            <h1>404</h1>
            <div className="not-found__message">
                Page not found
                <Link to={budgetPath} replace>
                    <span aria-hidden="true">←</span> Back to budget
                </Link>
            </div>
        </main>
    );
}
