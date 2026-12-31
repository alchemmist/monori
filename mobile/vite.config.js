import { resolve } from "node:path";
const web = resolve("../web");
export default {
    publicDir: `${web}/public`,
    resolve: {
        alias: {
            "@platform": resolve("android/platform"),
            "./pages/SettingsPage.jsx": resolve("android/platform/Settings.jsx"),
            "./Sidebar.jsx": resolve("common/Navigation.jsx"),
            "./pages/AccountsPage.jsx": resolve("common/Accounts.jsx"),
            "@gravity-ui/icons": `${web}/node_modules/@gravity-ui/icons`,
            "./pages/TransactionsPage.jsx": resolve("common/Ledger.jsx"),
            "./useBudgetEditor.js": resolve("common/budget.js"),
            "react-router-dom": `${web}/node_modules/react-router-dom`,
            "@web": `${web}/src`,
            react: `${web}/node_modules/react`,
            "react-dom": `${web}/node_modules/react-dom`,
            "@mantine": `${web}/node_modules/@mantine`,
        },
    },
    build: { target: "chrome120" },
    // The browser client expects synchronous storage. Never persist its bearer or drafts.
    define: {
        "import.meta.env.VITE_MONTH_ONLY": JSON.stringify("true"),
        localStorage: "globalThis.monoriMemory",
        sessionStorage: "globalThis.monoriMemory",
    },
};
