import { useEffect, useRef, useState } from "react";
import { Button } from "@mantine/core";
import mediumZoom from "medium-zoom";
import { api } from "../api.js";
import type { Id } from "../types.js";
import Txt from "../ui/Txt.jsx";
import "./BrowserPreview.css";

function Snapshot({ image }: { image: Blob }) {
    const ref = useRef<HTMLImageElement>(null);
    useEffect(() => {
        const node = ref.current!;
        const url = URL.createObjectURL(image);
        node.src = url;
        const zoom = mediumZoom(node, {
            margin: 12,
            background: "var(--mantine-color-body, Canvas)",
        });
        return () => {
            zoom.detach();
            URL.revokeObjectURL(url);
        };
    }, [image]);
    return (
        <button
            type="button"
            className="bank-preview-open"
            aria-label="Enlarge browser screenshot"
            onClick={(event) => {
                if (event.target === event.currentTarget) ref.current?.click();
            }}
        >
            <img ref={ref} alt="Bank browser screenshot" />
        </button>
    );
}

export default function BrowserPreview({ id, runId }: { id: Id; runId: string | undefined }) {
    const active = runId !== undefined;
    const [previousRun, setPreviousRun] = useState(runId);
    const [image, setImage] = useState<Blob>();
    const [loading, setLoading] = useState(false);
    const [failed, setFailed] = useState(false);
    const request = useRef<AbortController | null>(null);
    if (previousRun !== runId) {
        setPreviousRun(runId);
        setLoading(false);
        setFailed(false);
        if (active) setImage(undefined);
    }
    useEffect(
        () => () => {
            request.current?.abort();
            request.current = null;
        },
        [runId],
    );
    const capture = async () => {
        if (request.current || runId === undefined) return;
        const controller = new AbortController();
        request.current = controller;
        setFailed(false);
        setLoading(true);
        try {
            const blob = await api.browserPreview(id, runId, controller.signal);
            if (!controller.signal.aborted) setImage(blob);
        } catch {
            if (!controller.signal.aborted) setFailed(true);
        } finally {
            if (request.current === controller) {
                request.current = null;
                if (!controller.signal.aborted) setLoading(false);
            }
        }
    };
    function previewControls() {
        return (
            <>
                {active && (
                    <Button
                        variant="light"
                        size="xs"
                        loading={loading}
                        onClick={() => void capture()}
                    >
                        {image ? "Refresh screenshot" : "Take screenshot"}
                    </Button>
                )}
                {active && failed && (
                    <div role="status">Browser not available. Try again while sync is active.</div>
                )}
            </>
        );
    }
    if (!active && !image) return null;
    return (
        <div className="bank-preview">
            {previewControls()}
            {image && <Snapshot image={image} />}
            <Txt caption tone="secondary">
                {active
                    ? "May show private bank details. If stored, encrypted copies expire after one day."
                    : "Last screenshot · Close tab to clear this view"}
            </Txt>
        </div>
    );
}
