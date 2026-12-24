import { submitOnEnter } from "../ui/submitOnEnter.js";
import { useState } from "react";
import { Bell } from "@gravity-ui/icons";
import { Button, Group, Modal, Paper, Stack, Text, Textarea, TextInput } from "@mantine/core";
import { z } from "zod";
import { useStore } from "../store.js";
import { api, readToken } from "../api.js";
import { showToast } from "../ui/notify.js";

const draftSchema = z.strictObject({ id: z.uuid(), title: z.string(), message: z.string() });
type Draft = z.infer<typeof draftSchema>;

export function readPendingAnnouncement(key: string): Draft | null {
    try {
        return draftSchema.nullable().parse(JSON.parse(sessionStorage.getItem(key) ?? "null"));
    } catch {
        return null;
    }
}

export function AnnouncementComposer({ users }: { users: number }) {
    const [session] = useState(readToken);
    const owner = useStore((state) => state.user?.id);
    const storageKey = `monori:pending-announcement:${String(owner)}`;
    const [retry, setRetry] = useState<Draft | null>(() => readPendingAnnouncement(storageKey));
    const [opened, open] = useState(false);
    const [title, setTitle] = useState(retry?.title ?? "");
    const [message, setMessage] = useState(retry?.message ?? "");
    const [draft, preview] = useState<Draft | null>(retry);
    const [busy, setBusy] = useState(false);
    const failed = retry?.id === draft?.id;

    async function send(payload: Draft) {
        if (session !== readToken()) {
            open(false);
            showToast({ title: "Session changed. Reload before sending.", theme: "danger" });
            return;
        }
        if (
            retry &&
            retry.id !== payload.id &&
            !window.confirm(
                "The previous notification may already have been delivered. Send this edited version as a separate notification to everyone?",
            )
        )
            return;
        try {
            sessionStorage.setItem(storageKey, JSON.stringify(payload));
        } catch {
            showToast({
                title: "Enable tab storage before sending a notification.",
                theme: "danger",
            });
            return;
        }
        setBusy(true);
        setRetry(null);
        try {
            const { recipients } = await api.publishAnnouncement(payload, session);
            sessionStorage.removeItem(storageKey);
            open(false);
            preview(null);
            setTitle("");
            setMessage("");
            window.dispatchEvent(new Event("monori:announcements"));
            if (session !== readToken()) return;
            showToast({
                title: "Notification sent",
                content: `Delivered to ${recipients} users.`,
                theme: "success",
            });
        } catch {
            setRetry(payload);
        } finally {
            setBusy(false);
        }
    }

    return (
        <>
            <Button size="xs" leftSection={<Bell />} onClick={() => open(true)}>
                New notification
            </Button>
            <Modal
                opened={opened}
                onClose={() => {
                    if (!busy) open(false);
                }}
                title={draft == null ? "New notification" : "Review notification"}
                centered
                size="lg"
            >
                <Stack onKeyDown={submitOnEnter}>
                    <Text size="sm" c="dimmed">
                        All current users ({users}), including you. This will appear in their
                        notification center, not by email.
                    </Text>
                    {draft == null ? (
                        <>
                            <TextInput
                                label="Title"
                                placeholder="What’s new in Monori"
                                maxLength={100}
                                value={title}
                                onChange={(e) => setTitle(e.currentTarget.value)}
                                data-autofocus
                            />
                            <Textarea
                                label="Message"
                                placeholder="Describe the feature and where to find it…"
                                autosize
                                minRows={5}
                                maxRows={12}
                                maxLength={2000}
                                value={message}
                                onChange={(e) => setMessage(e.currentTarget.value)}
                                description={`${message.length} / 2000`}
                            />
                            <Group justify="end">
                                <Button
                                    data-enter-submit
                                    disabled={!title.trim() || !message.trim()}
                                    onClick={() => {
                                        preview(
                                            retry?.title === title.trim() &&
                                                retry.message === message.trim()
                                                ? retry
                                                : {
                                                      id: crypto.randomUUID(),
                                                      title: title.trim(),
                                                      message: message.trim(),
                                                  },
                                        );
                                    }}
                                >
                                    Preview
                                </Button>
                            </Group>
                        </>
                    ) : (
                        <>
                            <Paper
                                withBorder
                                p="md"
                                radius="md"
                                style={{ overflowWrap: "anywhere" }}
                            >
                                <Text fw={600}>{draft.title}</Text>
                                <Text size="sm" mt="xs" style={{ whiteSpace: "pre-wrap" }}>
                                    {draft.message}
                                </Text>
                            </Paper>
                            <Text size="sm">Once sent, this notification cannot be recalled.</Text>
                            {failed && (
                                <Text role="alert" c="var(--m-expense)" size="sm">
                                    Delivery could not be confirmed. Retry without editing to avoid
                                    duplicates.
                                </Text>
                            )}
                            <Group justify="space-between">
                                <Button
                                    variant="subtle"
                                    disabled={busy}
                                    onClick={() => preview(null)}
                                >
                                    Edit
                                </Button>
                                <Button loading={busy} onClick={() => void send(draft)}>
                                    {failed ? "Retry" : "Send to everyone"}
                                </Button>
                            </Group>
                        </>
                    )}
                </Stack>
            </Modal>
        </>
    );
}
