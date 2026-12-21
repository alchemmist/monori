import { useState } from "react";
import { Bell } from "@gravity-ui/icons";
import { Button, Group, Modal, Paper, Stack, Text, Textarea, TextInput } from "@mantine/core";
import { api, readToken } from "../api.js";
import { showToast } from "../ui/notify.js";

export function AnnouncementComposer({ users }: { users: number }) {
    const [session] = useState(readToken);
    const [editing, setEditing] = useState(true);
    const [opened, open] = useState(false);
    const [title, setTitle] = useState("");
    const [message, setMessage] = useState("");
    const [draft, preview] = useState<{ id: string; title: string; message: string } | null>(null);
    const [busy, setBusy] = useState(false);
    const [failed, setFailed] = useState(false);

    async function send() {
        if (draft == null || busy) return;
        if (session !== readToken()) {
            open(false);
            showToast({ title: "Session changed. Reload before sending.", theme: "danger" });
            return;
        }
        setBusy(true);
        setFailed(false);
        try {
            const { recipients } = await api.publishAnnouncement(draft, session);
            if (session !== readToken()) return;
            window.dispatchEvent(new Event("monori:announcements"));
            open(false);
            preview(null);
            setEditing(true);
            setTitle("");
            setMessage("");
            showToast({
                title: "Notification sent",
                content: `Delivered to ${recipients} users.`,
                theme: "success",
            });
        } catch {
            setFailed(true);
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
                title={editing ? "New notification" : "Review notification"}
                centered
                size="lg"
            >
                <Stack>
                    <Text size="sm" c="dimmed">
                        All current users ({users}), including you. This will appear in their
                        notification center, not by email.
                    </Text>
                    {editing || draft == null ? (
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
                                    disabled={!title.trim() || !message.trim()}
                                    onClick={() => {
                                        if (
                                            draft?.title !== title.trim() ||
                                            draft.message !== message.trim()
                                        ) {
                                            preview({
                                                id: crypto.randomUUID(),
                                                title: title.trim(),
                                                message: message.trim(),
                                            });
                                            setFailed(false);
                                        }
                                        setEditing(false);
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
                                    onClick={() => setEditing(true)}
                                >
                                    Edit
                                </Button>
                                <Button loading={busy} onClick={() => void send()}>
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
