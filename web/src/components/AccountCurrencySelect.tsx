import { useEffect, useState } from "react";
import {
    currencyOptions,
    loadCurrencies,
    normalizeCurrency,
    type Currency,
} from "../currencies.js";
import { FSelect } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";

export default function AccountCurrencySelect({
    initial,
    value,
    onChange,
}: {
    initial: string | undefined;
    value: string;
    onChange: (code: string) => void;
}) {
    const [catalog, setCatalog] = useState<Currency[] | null>();
    useEffect(() => {
        void loadCurrencies().then(setCatalog, () => setCatalog(null));
    }, []);

    const current = normalizeCurrency(value);
    return (
        <>
            <FSelect
                label="Currency"
                value={current}
                onChange={onChange}
                disabled={catalog == null}
                data={catalog ? currencyOptions(catalog, initial) : [current]}
            />
            {catalog === null && (
                <Txt role="status" tone="secondary" caption>
                    Could not load currencies. Reopen this form to try again.
                </Txt>
            )}
        </>
    );
}
