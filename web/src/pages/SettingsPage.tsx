import { useNewYearPreference } from "../useNewYearPreference.js";
import { useBudgetTotalPosition } from "../useBudgetTotalPosition.js";
import SsoButton from "../components/SsoButton.jsx";
import {
    Switch,
    Button,
    SegmentedControl,
    TextInput,
    Stack,
    Group,
    CopyButton,
} from "@mantine/core";
import { useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import type { ThemePreference } from "../types.js";

import { FSelect } from "../ui/fields.jsx";

import { api } from "../api.js";
import RatesPanel from "../components/RatesPanel.jsx";
import { DEFAULT_CURRENCY, currencyOptions } from "../currencies.js";
import { seedDemoData } from "../demo/seedDemo.js";
import InlineSelect from "../ui/InlineSelect.jsx";
import { isDemo, useStore } from "../store.js";
import { fmtDate } from "../format.js";
import "./settings.css";

function Section({ title, children }: { title: string; children: ReactNode }) {
    return (
        <section>
            <h2 className="settings__section-title">{title}</h2>
            <div className="card settings__group">{children}</div>
        </section>
    );
}

function Row({
    label,
    hint,
    hintBad = false,
    children,
}: {
    label: string;
    hint?: string;
    hintBad?: boolean;
    children: ReactNode;
}) {
    return (
        <div className="settings__row">
            <div>
                <div className="settings__label">{label}</div>
                {hint != null && hint !== "" && (
                    <div className={`settings__hint${hintBad ? " settings__hint_bad" : ""}`}>
                        {hint}
                    </div>
                )}
            </div>
            {children}
        </div>
    );
}

function McpAccess() {
    const [token, setToken] = useState("");
    const [busy, setBusy] = useState(false);
    const [status, setStatus] = useState("");
    const update = async (action: "create" | "revoke") => {
        setBusy(true);
        setStatus("");
        try {
            if (action === "create") {
                const result = await api.rotateMcpToken();
                setToken(result.token);
            } else {
                await api.revokeMcpToken();
                setToken("");
                setStatus("MCP access revoked.");
            }
        } catch {
            setStatus("Could not update MCP access. Please try again.");
        } finally {
            setBusy(false);
        }
    };
    return (
        <Section title="MCP access">
            <Stack p="md" gap="sm">
                <div className="settings__hint">
                    A trusted agent can read, change and delete your financial data. Creating a
                    token immediately replaces the previous one.{" "}
                    <a href="/docs/mcp" target="_blank" rel="noreferrer">
                        Setup guide
                    </a>
                </div>
                <TextInput
                    label="Server URL"
                    readOnly
                    value={`${window.location.origin}/api/mcp`}
                />
                {token !== "" && (
                    <>
                        <TextInput
                            label="Personal token"
                            description="Save this now. You cannot retrieve it later."
                            readOnly
                            value={token}
                        />
                        <Group>
                            <CopyButton value={token}>
                                {({ copied, copy }) => (
                                    <Button onClick={copy}>
                                        {copied ? "Copied" : "Copy token"}
                                    </Button>
                                )}
                            </CopyButton>
                            <Button variant="subtle" onClick={() => setToken("")}>
                                Hide token
                            </Button>
                        </Group>
                    </>
                )}
                <Group>
                    <Button disabled={busy} onClick={() => void update("create")}>
                        Create MCP token
                    </Button>
                    <Button
                        disabled={busy}
                        variant="outline"
                        data-tone="danger"
                        onClick={() => void update("revoke")}
                    >
                        Revoke access
                    </Button>
                </Group>
                {status !== "" && <div role="status">{status}</div>}
            </Stack>
        </Section>
    );
}

export default function SettingsPage({
    theme,
    onThemeChange,
    onMigrate,
}: {
    theme: ThemePreference;
    onThemeChange: (value: ThemePreference) => void;
    onMigrate: () => void;
}) {
    const [decorations, setDecorations] = useNewYearPreference();
    const [totalPosition, setTotalPosition] = useBudgetTotalPosition();
    const user = useStore((s) => s.user);
    const navigate = useNavigate();
    const snapshot = useStore((s) => s.snapshot);
    const load = useStore((s) => s.load);
    const notify = useStore((s) => s.notify);
    const patchMe = useStore((s) => s.patchMe);
    const [exporting, setExporting] = useState(false);
    const [exportError, setExportError] = useState("");
    const [seedingDemo, setSeedingDemo] = useState(false);
    const setBaseCurrency = useStore((s) => s.setBaseCurrency);
    const [repricing, setRepricing] = useState(false);
    const base = snapshot?.baseCurrency ?? user?.baseCurrency ?? DEFAULT_CURRENCY;

    const changeBase = async (code: string) => {
        if (!code || code === base) return;
        setRepricing(true);
        try {
            await setBaseCurrency(code);
            notify({ title: `Now reporting in ${code}`, theme: "success" });
        } catch (e) {
            notify({
                title: "Could not change the reporting currency",
                theme: "danger",
                content: String(e),
            });
        } finally {
            setRepricing(false);
        }
    };

    const endSession = () => {
        void navigate("/logout", { replace: true });
    };

    const exportXlsx = async () => {
        setExporting(true);
        setExportError("");
        try {
            const blob = await api.exportXlsx();
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = "monori-export.xlsx";
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(() => URL.revokeObjectURL(url), 10000);
        } catch (e) {
            setExportError(e instanceof Error ? e.message : "Export failed");
        } finally {
            setExporting(false);
        }
    };

    const loadDemoData = async () => {
        if (!snapshot) return;
        setSeedingDemo(true);
        try {
            const { imported, skipped, transfers } = await seedDemoData();
            await load();
            const added = imported + transfers;
            notify({
                title: added ? "Demo data added" : "Demo data is already loaded",
                theme: "success",
                ...(added
                    ? {
                          content: `${imported} transactions and ${transfers} transfers added${
                              skipped ? `; ${skipped} duplicates skipped` : ""
                          }.`,
                      }
                    : {}),
            });
        } catch (e) {
            await load();
            notify({ title: "Could not add demo data", theme: "danger", content: String(e) });
        } finally {
            setSeedingDemo(false);
        }
    };

    return (
        <div className="fade-in">
            <h1 className="page-title">Settings</h1>
            <div className="settings">
                {!isDemo() && user && (
                    <Section title="Account">
                        <div className="settings__identity">
                            <div className="settings__avatar" aria-hidden="true">
                                {user.email.slice(0, 1)}
                            </div>
                            <div>
                                <div className="settings__email">{user.email}</div>
                                <div className="settings__meta">
                                    {user.createdAt != null && user.createdAt !== "" && (
                                        <span>Joined {fmtDate(user.createdAt)}</span>
                                    )}
                                    {user.isAdmin === true && (
                                        <span className="settings__badge">Admin</span>
                                    )}
                                </div>
                            </div>
                        </div>
                        <SsoButton link />
                        <Row label="Session" hint="End this session on this device">
                            <Button variant="outline" data-tone="danger" onClick={endSession}>
                                Log out
                            </Button>
                        </Row>
                    </Section>
                )}

                <Section title="Currency">
                    <Row
                        label="Reporting currency"
                        hint={
                            repricing
                                ? "Repricing the ledger…"
                                : "What every total is expressed in. Each transaction keeps the" +
                                  " currency it was recorded in; changing this only changes what" +
                                  " they are added up as."
                        }
                    >
                        <InlineSelect
                            value={base}
                            onChange={(code) => void changeBase(code)}
                            data={currencyOptions(base)}
                        />
                    </Row>
                    <RatesPanel />
                </Section>

                {!isDemo() && user && <McpAccess key={user.id} />}
                <Section title="Appearance">
                    <Row label="Theme" hint="System follows your device">
                        <SegmentedControl<ThemePreference>
                            className="seg-l"
                            value={theme}
                            onChange={(v) => {
                                if (v !== theme) onThemeChange(v);
                            }}
                            data={[
                                { value: "light", label: "Light" },
                                { value: "dark", label: "Dark" },
                                { value: "system", label: "System" },
                            ]}
                        />
                    </Row>
                    <Row
                        label="New Year decorations"
                        hint="December 20 – January 10 on this device"
                    >
                        <Switch
                            aria-label="New Year decorations"
                            checked={decorations}
                            onChange={(event) => setDecorations(event.currentTarget.checked)}
                        />
                    </Row>
                    <Row
                        label="Budget Total and Avg columns"
                        hint="Left places Total and Avg immediately after Category in the year view"
                    >
                        <SegmentedControl<"left" | "right">
                            className="seg-l"
                            value={totalPosition}
                            onChange={setTotalPosition}
                            data={[
                                { value: "left", label: "Left" },
                                { value: "right", label: "Right" },
                            ]}
                        />
                    </Row>
                </Section>

                {!isDemo() && user && (
                    <Section title="Imports">
                        <Row
                            label="Default account"
                            hint="Where imports put transactions whose card number is missing — leave empty to assign them by hand"
                        >
                            <FSelect
                                className="settings__control"
                                placeholder="No default"
                                value={
                                    user.defaultAccountId != null
                                        ? String(user.defaultAccountId)
                                        : ""
                                }
                                onChange={(v) =>
                                    void patchMe({ defaultAccountId: v ? Number(v) : null }).catch(
                                        (e) =>
                                            notify({
                                                title: "Could not save the default account",
                                                theme: "danger",
                                                content: String(e),
                                            }),
                                    )
                                }
                                data={[
                                    { value: "", label: "No default" },
                                    ...(snapshot?.accounts ?? [])
                                        .filter((a) => !a.archived)
                                        .map((a) => ({ value: String(a.id), label: a.name })),
                                ]}
                            />
                        </Row>
                    </Section>
                )}

                <Section title="Data">
                    <Row
                        label="Export"
                        hint={exportError || "Download all data as a YNAB-style Excel workbook"}
                        hintBad={!!exportError}
                    >
                        <Button
                            variant="default"
                            loading={exporting}
                            onClick={() => void exportXlsx()}
                        >
                            Export to Excel
                        </Button>
                    </Row>
                    <Row
                        label="Migrate"
                        hint="Import categories, transactions and budgets from a YNAB-style workbook"
                    >
                        <Button variant="default" onClick={onMigrate}>
                            Migrate from spreadsheet
                        </Button>
                    </Row>
                    {!isDemo() && (
                        <Row
                            label="Demo data"
                            hint="Add the sample accounts, categories, budgets and transactions from the demo"
                        >
                            <Button
                                variant="default"
                                loading={seedingDemo}
                                disabled={!snapshot}
                                onClick={() => void loadDemoData()}
                            >
                                Add demo data
                            </Button>
                        </Row>
                    )}
                </Section>
            </div>
        </div>
    );
}
