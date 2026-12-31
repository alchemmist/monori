import { resolve } from "node:path";
const web = resolve("../../web");
export default {
    publicDir: `${web}/public`,
    resolve: {
        alias: {
            "./pages/SettingsPage.jsx": resolve("Settings.jsx"),
            "./Sidebar.jsx": resolve("Navigation.jsx"),
            "./pages/AccountsPage.jsx": resolve("Accounts.jsx"),
            "@gravity-ui/icons": `${web}/node_modules/@gravity-ui/icons`,
            "./pages/TransactionsPage.jsx": resolve("Ledger.jsx"),
            "./useBudgetEditor.js": resolve("budget.js"),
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
