import { DatePicker } from "@mantine/dates";
import type { DatePickerProps } from "@mantine/dates";
import "@mantine/dates/styles.css";

type Props =
    | (Omit<DatePickerProps<"range">, "ref"> & { type: "range" })
    | (Omit<DatePickerProps, "ref"> & { type: "default" });

export default function TransactionCalendar(props: Props) {
    const ariaLabels = {
        previousMonth: "Previous month",
        nextMonth: "Next month",
        monthLevelControl: "Choose month",
        yearLevelControl: "Choose year",
    };
    if (props.type === "range")
        return (
            <DatePicker {...props} type="range" allowSingleDateInRange ariaLabels={ariaLabels} />
        );
    return <DatePicker {...props} type="default" ariaLabels={ariaLabels} />;
}
