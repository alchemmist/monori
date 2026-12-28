import { parseExactRub } from "../../format.js";
import { Plus, Xmark } from "@gravity-ui/icons";
import { FAmountInput, FTextInput } from "../../ui/fields.jsx";
import InlineSelect from "../../ui/InlineSelect.jsx";
import { TransactionDateCell } from "../../components/TransactionDateFilter.jsx";
import { blank, issue, type Group } from "./model.js";
import type { Snapshot } from "../../types.js";
const fields = [
    "description",
    "amount",
    "direction",
    "bank_category",
    "mcc",
    "date",
    "account",
    "source",
    "comment",
].map((value) => ({
    value,
    label:
        value === "mcc" ? "MCC" : value.charAt(0).toUpperCase() + value.slice(1).replace("_", " "),
}));
function operators(field: string) {
    switch (field) {
        case "date":
            return ["year", "month", "before", "after", "equals", "between"];
        case "amount":
            return ["above", "below", "equals", "at least", "at most", "between"];
        case "account":
        case "direction":
            return ["equals"];
        default:
            return ["contains", "equals", "starts", "excludes"];
    }
}
export default function Tree({
    group,
    set,
    accounts,
    depth = 1,
}: {
    group: Group;
    set: (g: Group) => void;
    accounts: Snapshot["accounts"];
    depth?: number;
}) {
    const update = (i: number, item: Group["nodes"][number]) =>
        set({ ...group, nodes: group.nodes.map((n, j) => (i === j ? item : n)) });
    return (
        <div className="tree">
            <div className="flex">
                Match{" "}
                <InlineSelect
                    data={["all", "any"]}
                    value={group.mode}
                    onChange={(v) => set({ ...group, mode: v === "all" ? "all" : "any" })}
                />{" "}
                conditions
            </div>
            {group.nodes.map((n, i) => {
                const remove = group.nodes.length > 1 && (
                    <button
                        className="icon"
                        aria-label={"nodes" in n ? "Remove group" : "Remove condition"}
                        onClick={() =>
                            set({ ...group, nodes: group.nodes.filter((_, j) => i !== j) })
                        }
                    >
                        <Xmark />
                    </button>
                );
                if ("nodes" in n)
                    return (
                        <div key={i}>
                            <Tree
                                group={n}
                                accounts={accounts}
                                depth={depth + 1}
                                set={(g) => update(i, g)}
                            />
                            {remove}
                        </div>
                    );
                const magnitude = (v: string) => (v.trim() === "" ? "" : String(parseExactRub(v)));
                const validateAmount = () => {
                    return issue(
                        n.field === "amount"
                            ? { ...n, value: magnitude(n.value), end: magnitude(n.end ?? "") }
                            : n,
                    );
                };

                const problem = validateAmount();
                const change = (value: string) => update(i, { ...n, value });
                const changeEnd = (end: string) => update(i, { ...n, end });
                const renderValue = () => {
                    return n.field === "account" || n.field === "direction" ? (
                        <InlineSelect
                            value={n.value}
                            data={
                                n.field === "account"
                                    ? accounts.map((a) => ({
                                          label: a.name,
                                          value: String(a.id),
                                      }))
                                    : ["income", "expense"]
                            }
                            onChange={change}
                        />
                    ) : n.field === "amount" ? (
                        <FAmountInput placeholder="Amount" value={n.value} onChange={change} />
                    ) : n.op === "month" ? (
                        <InlineSelect
                            data={Array.from({ length: 12 }, (_, i) => ({
                                value: String(i + 1).padStart(2, "0"),
                                label: new Date(2026, i, 1).toLocaleString("en-US", {
                                    month: "long",
                                }),
                            }))}
                            value={n.value}
                            onChange={change}
                        />
                    ) : n.field === "date" && n.op !== "year" ? (
                        <TransactionDateCell
                            label={n.op === "between" ? "Start date" : "Date"}
                            value={n.value}
                            onChange={change}
                            onInvalid={change}
                        />
                    ) : (
                        <FTextInput
                            placeholder={n.op === "year" ? "YYYY" : "Value"}
                            value={n.value}
                            maxLength={256}
                            onChange={(e) => change(e.currentTarget.value)}
                        />
                    );
                };
                return (
                    <div className="line" key={i}>
                        <InlineSelect
                            data={fields}
                            value={n.field}
                            onChange={(field) => {
                                if (field === n.field) return;
                                update(i, {
                                    field,
                                    end: "",
                                    op: operators(field)[0]!,
                                    value: field === "direction" ? "expense" : "",
                                });
                            }}
                        />
                        <InlineSelect
                            data={operators(n.field)}
                            value={n.op}
                            onChange={(op) => {
                                if (op === n.op) return;
                                update(i, {
                                    ...n,
                                    op,
                                    end: "",
                                    value: n.field === "date" ? "" : n.value,
                                });
                            }}
                        />
                        {renderValue()}
                        {n.op === "between" &&
                            (n.field === "amount" ? (
                                <FAmountInput
                                    placeholder="Upper bound"
                                    value={n.end ?? ""}
                                    onChange={changeEnd}
                                />
                            ) : (
                                <TransactionDateCell
                                    label="End date"
                                    value={n.end ?? ""}
                                    onChange={changeEnd}
                                    onInvalid={changeEnd}
                                />
                            ))}
                        {problem !== "" && <small role="alert">{problem}</small>}
                        {n.field === "amount" && (
                            <small>
                                Use a non-negative amount in each account’s currency. No conversion
                                is applied. Choose Direction for income or expense.
                            </small>
                        )}
                        {remove}
                    </div>
                );
            })}
            <div className="flex">
                <button
                    className="link"
                    disabled={group.nodes.length >= 32}
                    onClick={() => set({ ...group, nodes: [...group.nodes, blank()] })}
                >
                    <Plus />
                    Condition
                </button>
                {depth < 5 && (
                    <button
                        className="link"
                        disabled={group.nodes.length >= 32}
                        onClick={() =>
                            set({
                                ...group,
                                nodes: [...group.nodes, { mode: "any", nodes: [blank()] }],
                            })
                        }
                    >
                        <Plus />
                        Group
                    </button>
                )}
            </div>
        </div>
    );
}
