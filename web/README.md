# Monori frontend

The React and TypeScript app uses Vite and the MFK WebAssembly module. Run these commands from the repository root after [project setup](../README.md):

- Start `make api` and `make web` in separate terminals. `make web` builds the WebAssembly module before starting Vite.
- Run `make type-front` for TypeScript and type-aware lint checks.
- Run `make t-front` for the full Vitest suite, or `make vitest-unit` and `make vitest-components` separately.
- Run `make t-slow` for Playwright journeys against an isolated stack and `make t-visual` for screenshot comparisons.

## Testing

Component tests render one screen in jsdom under vitest (`environment: "jsdom"`), interact like a user, and assert on the DOM. Run them with `npx vitest run` from `web/` (or `npx vitest run --coverage`); the same runner drives the Stryker mutation gate, so new tests are kept honest.

Use the helpers in `src/test/render.tsx`:

- `renderUI(ui)` wraps the tree in the app's `MantineProvider` (light theme, `env="test"` to drop mount transitions) plus `Notifications`, and returns `{ user, ...result }` where `user` is a `userEvent` session with `delay: null`.
- The zustand store in `src/store.ts` is the app's only data source.
- `atDemo()` puts the app on `/demo`, where the store runs entirely off the bundled sample dataset and never touches the network — this is what page tests use, so they exercise the real store code paths.
- `seed({ ... })` writes a minimal hand-built snapshot straight into the store, for empty states and edge shapes the demo data does not contain.
- Anything that must hit the server is tested by mocking `src/api.ts` directly (`vi.spyOn(api, "...")`), not a network layer.
- `resetStore()` between tests, since zustand keeps state on the module, not the React tree.

Tests assert user-visible behavior (roles, text, DOM state), not implementation details. Decorative canvases (`Meadow.tsx`, `GlyphFlower.tsx`) and full-stack journeys owned by the e2e suite are out of scope here.
