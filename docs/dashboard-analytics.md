# Dashboard & analytics

The **Dashboard** page has two halves: a set of charts and KPIs up top, and a
full annual report below. Everything is derived in the browser from the snapshot
by the pure functions in `web/src/engine/analytics.js`, using **categorized**
transactions only — uncategorized rows and income categories are handled
appropriately per chart, and income is excluded from expense analysis.

## Arrange the dashboard

On a wide screen, select the **pencil** next to the account filter. Drag a card by
its grip, or drag either lower corner to resize it. The dashboard and yearly
analytics have separate grids. Cards stay in their own section. When you widen
a card, its neighbor slides sideways if there is room, then moves down.
Horizontal edges snap to 96 positions across the grid, so two equal cards
can span the same width as three minimum-width cards.

**Save** stores both sections in your account. Open the dashboard on another
device or reload it to see the saved layout. If another device saved changes
first, **Cancel** discards your draft and reloads the latest layout. To restore
the original positions, choose **Reset layout**, confirm, then **Save**. Narrow
screens use the standard mobile layout without changing your saved positions.

The first browser with an existing layout imports it only if the account
has no saved layout. To recover edits saved by an older tab, open Edit layout
in the same browser, select Load browser layout, review the draft, then Save
or Cancel. This never replaces the account layout automatically.
The demo reads legacy layouts until its first save, then uses a separate
v2 browser key for half steps. Both category chart selections remain local.

## KPIs

A row of headline numbers:

- **Net year-to-date** — income minus expense so far this year.
- **Savings rate** — the share of income kept, colored by sign.
- **Avg monthly spend** — mean expense over the last 12 months.
- **Spent this month**, **Daily rate** (per-day pace this month), and a
  **Month forecast** projecting the month's total from the current pace.

## Charts

- **Income vs. expense trend** — a time series over a selectable range: 6 months,
  1 / 3 / 5 years, year-to-date, or all time (with a custom range picker).
- **Category donut** — spending by category for a chosen year.
- **Month-over-month** and **plan vs. fact** views comparing budgeted against
  actual per month.

The per-category view of a whole year lives in the annual report below, as
**Categories through the year**.

Charts are rendered with the Gravity UI charts library and share a theme so
colors line up across views. Each is wrapped in an error boundary so a single
bad chart cannot take the page down.

## The annual report

Pick a year and get a structured review:

- **Savings rate** for the year.
- **Budget discipline** — the hit rate, i.e. the share of active category-months
  that came in at or under budget (green ≥ 80%, amber ≥ 60%, red below), the total
  overrun in rubles, and the worst category by overrun. A per-category ×
  per-month grid (`disciplineMatrix`) shows budgeted vs. spent for every cell.
- **Plan vs. fact** for the year and **expenses year over year**.
- **Categories through the year** — the whole year split per category, Jan–Dec.
  *Stacked* shows what each month is made of, *Lines* shows how one category
  drifts across the year; the switch is in the card's header. The biggest
  categories get their own color and everything past the palette is summed into
  a neutral **Other**, so a long tail of small categories cannot bury the rest.
  Months that haven't happened yet stay blank instead of reading as zero.
- **Yearly report, all time** — a table of income, expense, net, and savings rate
  per year.
- **Spending patterns**:
    - **By weekday** — the expense distribution across Monday–Sunday.
    - **By day of month** — a 1–31 profile of when in the month money goes out.
- **Top merchants** — the top 10 by spend, with counts. Merchants are grouped by a
  normalized key (uppercased description, digits stripped, first few words).
- **Top merchants by category** — choose an expense category to rank its top 10
  merchants for the selected year. Split purchases contribute only the selected
  category's part; linked refunds reduce their original merchant's spending.
- **Category spending, all time** — choose an expense category to follow its net
  monthly spending from its first transaction month to its last, across all years.
  The axis includes the year, and months without spending between those endpoints
  are zero. This chart is independent of the annual report's year selector.
  Categories with the same name are distinguished by their group in both selectors.
- **Transaction stats** — count, median expense, and largest single transaction.

The weekday and day-of-month charts share a desktop row and stack consecutively
on narrow screens. The yearly report table spans the full grid width.

## Notes on the numbers

- Everything is computed off categorized transactions; if a chart looks light,
  check for uncategorized rows on the [Transactions](transactions.md) page.
- All money flows through as integer kopecks and is formatted to rubles only for
  display, so totals reconcile exactly with the budget grid.

A dedicated, configurable **Reports** builder (label-selector charts, chart-type
switching) is planned in issue #18; a spending-activity calendar heatmap in
issue #14.
