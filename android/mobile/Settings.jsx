import React, { useEffect, useSyncExternalStore } from "react";
import { Button, Switch } from "@mantine/core";
import SettingsPage from "@web/pages/SettingsPage.tsx";
import { isDemo } from "@web/store.ts";
import { current, subscribe, loadVersion, run } from "./updates.js";
import { t } from "./labels.js";
import "./updates.css";

const errors = {
    unconfigured: "This build has no update verification key.",
    limit: "GitHub is busy. Try again later.",
    unavailable: "No signed Android release is available right now.",
    incompatible: "This update does not support your device.",
    network: "Check your connection and free space, then try again.",
    invalid: "Update verification failed. Nothing was installed.",
    busy: "An update is already in progress.",
};
function Application() {
    const s = useSyncExternalStore(subscribe, current);
    useEffect(() => {
        void loadVersion();
    }, []);
    const demo = isDemo();
    const checking = s.busy === "check";
    const offered = ["available", "ready", "permission"].includes(s.phase);
    const downloading = s.busy === "download";
    const ready = s.phase !== "available";
    const hint = s.issue
        ? errors[s.issue]
        : s.phase === "done"
          ? "Preview complete. No APK was installed."
          : s.phase === "current"
            ? "You’re up to date."
            : demo
              ? "Offline preview · No installation"
              : "Stable releases from GitHub";
    return (
        <section className="app-updates">
            <h2 className="settings__section-title">{t("Application")}</h2>
            <div className="card settings__group">
                <div className="settings__row">
                    <div>
                        <div className="settings__label">Monori {s.version}</div>
                        <div
                            className={`settings__hint ${s.issue ? "settings__hint_bad" : ""}`}
                            role="status"
                        >
                            {t(hint)}
                        </div>
                    </div>
                    {!offered && (
                        <Button
                            variant="outline"
                            loading={checking}
                            disabled={!!s.busy}
                            onClick={() => run("check")}
                        >
                            {t("Check for updates")}
                        </Button>
                    )}
                </div>
                {offered && (
                    <div className="settings__row update-detail">
                        <strong>
                            {t(ready ? "Ready to install" : "Update available")} · {s.available}
                        </strong>
                        <div className="settings__hint">{s.notes}</div>
                        {downloading ? (
                            <>
                                <progress value={s.progress} max="100" />
                                <span>
                                    {s.progress === 100 ? t("Verifying…") : `${s.progress}%`}
                                </span>
                            </>
                        ) : (
                            <>
                                {ready && (
                                    <div className="settings__hint">
                                        {t(
                                            s.phase === "permission"
                                                ? "Allow installs from Monori in Android settings, then tap Install again."
                                                : "Save your work first. Open Monori again after installation.",
                                        )}
                                    </div>
                                )}
                                <Button
                                    disabled={!!s.busy}
                                    onClick={() => run(ready ? "install" : "download")}
                                >
                                    {ready
                                        ? t(demo ? "Finish preview" : "Install")
                                        : `${t("Download")} · ${(s.size / 1000000).toFixed(1)} MB`}
                                </Button>
                            </>
                        )}
                    </div>
                )}
                {!demo && (
                    <div className="settings__row">
                        <div>
                            <div className="settings__label">{t("Check daily")}</div>
                            <div className="settings__hint">
                                {s.last
                                    ? `${t("Last checked")} · ${new Date(s.last).toLocaleString()}`
                                    : t("On launch, without downloading")}
                            </div>
                        </div>
                        <Switch
                            aria-label={t("Check daily")}
                            disabled={!!s.busy}
                            checked={!!s.auto}
                            onChange={() => run("auto")}
                        />
                    </div>
                )}
            </div>
        </section>
    );
}
export default function Settings(props) {
    return (
        <SettingsPage {...props} showAnnualBudget={false}>
            <Application />
        </SettingsPage>
    );
}
