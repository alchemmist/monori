import type { Dispatch, SetStateAction } from "react";
import type { AvailableConnector } from "../types.js";
import { FTextInput } from "../ui/fields.jsx";
export function accountInputs(
    connector: AvailableConnector,
    accountFields: Record<string, string>,
    setAccountFields: Dispatch<SetStateAction<Record<string, string>>>,
) {
    return connector.accountParams.map((p) => (
        <FTextInput
            key={p.name}
            label={p.label}
            placeholder={p.help}
            title={p.help}
            value={accountFields[p.name] ?? ""}
            onChange={(e) =>
                setAccountFields((prev) => ({
                    ...prev,
                    [p.name]: e.target.value,
                }))
            }
        />
    ));
}
