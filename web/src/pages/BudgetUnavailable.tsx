import InlineSelect from "../ui/InlineSelect.jsx";
export function BudgetUnavailable({
    year,
    years,
    setYear,
}: {
    year: number;
    years: number[];
    setYear: (year: number) => void;
}) {
    return (
        <div className="fade-in">
            <div className="budget-toolbar">
                <h1 className="page-title" style={{ margin: 0 }}>
                    Budget
                </h1>
                <InlineSelect
                    value={String(year)}
                    onChange={(v) => setYear(+v)}
                    data={years.map(String)}
                />
            </div>
            <p role="alert">Cannot calculate budget for {year}. Try another year.</p>
        </div>
    );
}
