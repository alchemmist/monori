import React, { useState } from "react";
import { Button, Stack } from "@mantine/core";
import SettingsPage from "@web/pages/SettingsPage.tsx";
import { isDemo } from "@web/store.ts";
import { capabilities, native } from "./bridge";
import { t } from "../../common/labels.js";

function DeviceSettings() {
    const [busy, setBusy] = useState(false);
    const [message, setMessage] = useState("");
    async function change(action, success) {
        if (busy) return;
        setBusy(true);
        setMessage("");
        try {
            await native(action);
            setMessage(t(success));
        } catch (error) {
            setMessage(t(error?.message || "Could not complete the request."));
        } finally {
            setBusy(false);
        }
    }
    return (
        <section>
            <h2 className="settings__section-title">{t("This device")}</h2>
            <Stack className="card settings__group" p="md">
                {!capabilities.personal && (
                    <>
                        <p>{t("Receive reminders and announcements without financial details.")}</p>
                        <Button
                            disabled={busy}
                            onClick={() => change("enablePush", "Notifications enabled")}
                        >
                            {t("Enable notifications")}
                        </Button>
                        <Button
                            variant="outline"
                            disabled={busy}
                            onClick={() => change("disablePush", "Notifications disabled")}
                        >
                            {t("Disable notifications")}
                        </Button>
                    </>
                )}
                <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() => change("forget", "Biometric sign-in disabled")}
                >
                    {t("Disable biometric sign-in")}
                </Button>
                <div role="status">{message}</div>
            </Stack>
        </section>
    );
}

export default function Settings(props) {
    return (
        <SettingsPage {...props} dataTools={false}>
            {!isDemo() && <DeviceSettings />}
        </SettingsPage>
    );
}
