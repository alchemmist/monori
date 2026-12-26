import { readFile } from "node:fs/promises";
import { calibration } from "./absolute.mjs";
import config from "./config.json" with { type: "json" };

const [file, ...reports] = process.argv.slice(2);
const load = async (path) => JSON.parse(await readFile(path, "utf8"));
console.log(
    JSON.stringify(
        calibration(config, await load(file), await Promise.all(reports.map(load))),
        null,
        2,
    ),
);
