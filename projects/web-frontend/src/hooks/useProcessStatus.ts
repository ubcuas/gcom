import { useEffect, useRef, useState } from "react";
import { socket } from "../api/socket";
import { LogLine, ProcessStatusFrame, ProcessStatusFrameSchema, ProcessStatusLevel } from "../schemas/processStatus";

// Log lines with an id for React keys. `marker` lines are added here, not sent by the Jetson.
export type LogEntry = LogLine & { id: number; marker?: boolean };

type UseProcessStatusResult = {
    // socket.io connection to web-backend
    backendConnected: boolean;
    // web-backend's link to the Jetson's /ws/status; null until the backend has said
    jetsonConnected: boolean | null;
    frame: ProcessStatusFrame | null;
    // Date.now() of the last frame
    lastFrameAt: number | null;
    logs: LogEntry[];
    skippedLogBytes: number;
    clearLogs: () => void;
};

// Oldest lines are dropped past this so a long session doesn't slow the page down
const MAX_LOG_LINES = 2000;

/**
 * Streams the Jetson's module states and logs while mounted, through web-backend over socket.io
 * (web-backend src/acms/process_status.py).
 *
 * web-backend acks the Jetson's frames, and the Jetson sends less detail while the radio link is
 * slow, so a frame's `level` can be lower than the `level` asked for here. The level is shared by
 * everyone viewing this page; with no viewers, web-backend asks the Jetson for `alive` only.
 */
export function useProcessStatus(level: ProcessStatusLevel, auto: boolean): UseProcessStatusResult {
    const [backendConnected, setBackendConnected] = useState(socket.connected);
    const [jetsonConnected, setJetsonConnected] = useState<boolean | null>(null);
    const [frame, setFrame] = useState<ProcessStatusFrame | null>(null);
    const [lastFrameAt, setLastFrameAt] = useState<number | null>(null);
    const [logs, setLogs] = useState<LogEntry[]>([]);
    const [skippedLogBytes, setSkippedLogBytes] = useState(0);

    const nextLogIdRef = useRef(0);
    // The settings to subscribe with, read on every (re)subscribe
    const settingsRef = useRef({ level, auto });
    settingsRef.current = { level, auto };

    useEffect(() => {
        let wasJetsonConnected = false;

        const appendLogs = (lines: Array<LogLine & { marker?: boolean }>) => {
            setLogs((previous) =>
                [...previous, ...lines.map((line) => ({ ...line, id: nextLogIdRef.current++ }))].slice(-MAX_LOG_LINES),
            );
        };

        // socket.io rooms don't survive a reconnect, so subscribe again on every connect
        const subscribe = () => {
            setBackendConnected(true);
            socket.emit("acms_status_subscribe", settingsRef.current);
        };
        const onDisconnect = () => {
            setBackendConnected(false);
            setJetsonConnected(null);
        };
        const onLink = (data: { connected?: unknown }) => {
            const connected = data?.connected === true;
            if (connected && wasJetsonConnected === false && nextLogIdRef.current > 0) {
                // The Jetson resends recent log lines on connect, so some below may repeat ones above
                appendLogs([{ module: "", stream: "out", line: "Jetson reconnected", marker: true }]);
            }
            wasJetsonConnected = connected;
            setJetsonConnected(connected);
        };
        const onFrame = (data: unknown) => {
            const parsed = ProcessStatusFrameSchema.safeParse(data);
            if (!parsed.success) {
                console.error("Process status: unexpected frame:", parsed.error);
                return;
            }
            setFrame(parsed.data);
            setLastFrameAt(Date.now());
            if (parsed.data.logs?.length) {
                appendLogs(parsed.data.logs);
            }
            const skipped = parsed.data.skipped_log_bytes ?? 0;
            if (skipped > 0) {
                setSkippedLogBytes((total) => total + skipped);
            }
        };

        socket.on("connect", subscribe);
        socket.on("disconnect", onDisconnect);
        socket.on("acms_status_link", onLink);
        socket.on("acms_process_status", onFrame);
        if (socket.connected) subscribe();

        return () => {
            socket.emit("acms_status_unsubscribe");
            socket.off("connect", subscribe);
            socket.off("disconnect", onDisconnect);
            socket.off("acms_status_link", onLink);
            socket.off("acms_process_status", onFrame);
        };
    }, []);

    useEffect(() => {
        if (socket.connected) {
            socket.emit("acms_status_settings", { level, auto });
        }
    }, [level, auto]);

    const clearLogs = () => {
        setLogs([]);
        setSkippedLogBytes(0);
    };

    return { backendConnected, jetsonConnected, frame, lastFrameAt, logs, skippedLogBytes, clearLogs };
}
