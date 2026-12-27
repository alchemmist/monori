import { useLayoutEffect, useRef } from "react";
import type { ReactNode } from "react";
import { ActionIcon, Menu, Tooltip } from "@mantine/core";

import { Plus } from "@gravity-ui/icons";

export function TransactionDock({ children }: { children: ReactNode }) {
    const dock = useRef<HTMLDivElement>(null);
    const actions = useRef<HTMLDivElement>(null);

    useLayoutEffect(() => {
        const shell = dock.current!;
        // Measure the natural row independently of the shell's animated width.
        const observer = new ResizeObserver(([entry]) => {
            if (entry) shell.style.width = `${entry.contentRect.width}px`;
        });
        observer.observe(actions.current!);
        return () => observer.disconnect();
    }, []);

    return (
        <div ref={dock} className="glass tx-dock" role="group" aria-label="Transaction actions">
            <div ref={actions} className="tx-dock-actions">
                {children}
            </div>
        </div>
    );
}

export function RowAction({
    label,
    icon: Icon,
    danger,
    onClick,
}: Parameters<typeof DockAction>[0]) {
    return (
        <Menu.Item
            leftSection={<Icon width={16} height={16} />}
            style={danger === true ? { color: "var(--m-expense-text)" } : undefined}
            onClick={onClick}
        >
            {label}
        </Menu.Item>
    );
}

export function DockAction({
    label,
    icon: Icon,
    tooltip,
    danger = false,
    onClick,
}: {
    label: string;
    icon: typeof Plus;
    tooltip?: string | undefined;
    danger?: boolean;
    onClick: () => void;
}) {
    return (
        <Tooltip
            label={tooltip ?? label}
            multiline
            maw={260}
            position="top"
            offset={8}
            openDelay={160}
            events={{ hover: true, focus: true, touch: true }}
        >
            <ActionIcon
                variant="subtle"
                size={30}
                style={danger ? { color: "var(--m-expense-text)" } : undefined}
                aria-label={label}
                onClick={onClick}
            >
                <Icon width={16} height={16} />
            </ActionIcon>
        </Tooltip>
    );
}
