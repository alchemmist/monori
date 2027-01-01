import { resolve } from "node:path";
import mobile from "../vite.config.js";

// Exercise the mobile aliases in jsdom, without overriding its read-only storage globals.
const config = mobile({ mode: "test" });
export default {
    resolve: {
        alias: {
            ...config.resolve.alias,
            "@testing-library/react": resolve("../web/node_modules/@testing-library/react"),
        },
    },
    test: { environment: "jsdom", include: ["common/Quick.test.jsx"] },
};
