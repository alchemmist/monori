# 05 — Product and interaction design

Build a finance tool people can use with one thumb at checkout. Study docs/screenshot.png, existing web theme tokens, iconography, labels, empty states and web/e2e journeys. Preserve Monori's identity while designing for Android. Do not copy a desktop table into a horizontally scrolling phone viewport.

## Navigation

Default compact navigation: Overview, Transactions, Budget, Accounts; settings and secondary tools reachable from a clearly labelled top-level menu. Prominent Add transaction action on daily screens, prefilled from account or category context. No extra tab just for a button. Preserve each tab's scroll position, month and filters. Back dismisses picker, editor, detail and then returns to the previous context. Confirm discarding dirty work. Support predictive back, edge-to-edge insets, keyboard and system bars. Expanded widths: navigation rail and list/detail panes where useful; handle split-screen and folding/resizing without losing selection.

## Visual hierarchy

- Use a restrained theme derived from existing Monori colors, light and dark palettes, consistent spacing and semantic typography. Tabular figures, aligned amounts, visible currency, unambiguous signs. Use whitespace and section headers rather than a card around every row. Negative amounts and overspending must be distinguishable without color.
- Overview: selected period and account scope, headline amounts, compact trend, attention items and recent activity. Drill-downs open the matching ledger context when supported. Do not conflate balance, available to budget and spendable category balance.
- Ledger: sticky date groups where useful, merchant/description first, category and account second, trailing signed amount. Distinguish split, linked refund, transfer and hidden states using accessible labels. Search and removable filters remain obvious. Make destructive actions explicit, never swipe-only.
- Editor: autofocus amount for new entries, expense/income choice, decimal keyboard, visible account/category/date, optional comment and advanced fields. Preserve typed values on validation failure. Save stays reachable above IME. Frequent path should not require opening several menus. No custom keypad unless demonstrably better for locale and accessibility.
- Budget: month switcher with Today, available header, collapsible groups and envelope rows. Tap for assigned, activity, carry, remaining, edit and drill-down. Provide annual comparison separately. Charts need labels and an accessible numerical alternative.

## Finish quality

Localize strings through Android resources, English default and Russian translations. Follow repository policy for source and documentation language; treat translated resources as product content. Handle plurals, long names, narrow widths, 200% font scale, dark mode and locale-specific dates and numbers. Touch targets ≥48dp. Verify TalkBack order, focus after errors, content descriptions and keyboard navigation. Provide loading, genuinely empty, filtered-empty, offline, stale, permission denied and retry states. Do not flash zeros before data arrives. Respect reduced motion. Check screenshots with synthetic data at compact and expanded sizes and fix clipping before calling a screen complete.
