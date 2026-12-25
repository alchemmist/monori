import type { UserEvent } from "@testing-library/user-event";
import { screen } from "./render.jsx";

export async function addFilter(user: UserEvent, name: string) {
    await user.click(screen.getByRole("button", { name: "Add filter" }));
    await user.click(await screen.findByRole("menuitem", { name }));
    if (name === "SQL") await screen.findByLabelText("SQL filter query");
    else if (name === "Amount") await screen.findByLabelText("Minimum amount");
    else if (name === "Date") await screen.findByLabelText("From date");
    else if (name === "Hide") await screen.findByRole("checkbox", { name: /^Hidden/ });
    else await screen.findAllByRole("option");
}
