import { DatePicker } from "@mantine/dates";
import type { DatePickerProps } from "@mantine/dates";
import "@mantine/dates/styles.css";

export default function TransactionCalendar(props: Omit<DatePickerProps<"range">, "ref">) {
    return <DatePicker {...props} type="range" />;
}
