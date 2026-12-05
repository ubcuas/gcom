import {
    Alert,
    Box,
    Button,
    Chip,
    FormControlLabel,
    MenuItem,
    Paper,
    Select,
    Stack,
    Switch,
    Table,
    TableBody,
    TableCell,
    TableContainer,
    TableHead,
    TableRow,
    ToggleButton,
    ToggleButtonGroup,
    Tooltip,
    Typography,
} from "@mui/material";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { LogEntry, useProcessStatus } from "../hooks/useProcessStatus";
import { ModuleStatus, PROCESS_STATUS_LEVELS, ProcessStatusFrame, ProcessStatusLevel } from "../schemas/processStatus";
import { useLocalStorage } from "../utils/useLocalStorage";

type ChipColor = "default" | "success" | "warning" | "error";

const LEVEL_LABELS: Record<ProcessStatusLevel, string> = {
    alive: "Running only",
    state: "State",
    warnings: "Warnings",
    logs: "All logs",
};

const LEVEL_DESCRIPTIONS: Record<ProcessStatusLevel, string> = {
    alive: "Whether each module is running",
    state: "Plus state, uptime, exit code and exception",
    warnings: "Plus log lines that look like warnings or errors",
    logs: "Plus every log line",
};

// What's between this page and the Jetson's status: browser -> web-backend (socket.io) -> Jetson
function linkChip(
    backendConnected: boolean,
    jetsonConnected: boolean | null,
): {
    label: string;
    color: ChipColor;
    hint: string;
} {
    if (!backendConnected) {
        return {
            label: "GCOM backend offline",
            color: "error",
            hint: "No socket.io connection to web-backend (is it running? is Socket Telemetry on in Settings?)",
        };
    }
    if (jetsonConnected === null) {
        return { label: "Connecting", color: "warning", hint: "Waiting for web-backend" };
    }
    if (!jetsonConnected) {
        return {
            label: "Jetson unreachable",
            color: "error",
            hint: "web-backend can't reach the Jetson's /ws/status: check ACMS_HOST and that gcs_commands_server runs",
        };
    }
    return { label: "Jetson connected", color: "success", hint: "web-backend is connected to the Jetson" };
}

const ORCHESTRATOR_CHIPS: Record<
    ProcessStatusFrame["orchestrator"],
    { label: string; color: ChipColor; hint: string }
> = {
    ok: { label: "main.py running", color: "success", hint: "main.py is updating its status" },
    stale: {
        label: "main.py stopped",
        color: "error",
        hint: "main.py stopped updating its status: the states below are its last known ones",
    },
    missing: {
        label: "main.py not found",
        color: "warning",
        hint: "No status from main.py: it hasn't started, or gcs_commands_server wasn't started by it",
    },
};

const STATE_COLORS: Record<string, ChipColor> = {
    running: "success",
    starting: "warning",
    stopping: "warning",
    crashed: "error",
};

// A frame every second is normal; no frame for this long means the link is struggling
const LATE_FRAME_MS = 3000;

const ERROR_LINE = /\b(ERROR|FATAL|CRITICAL)\b|Traceback \(most recent call last\)|\w(Error|Exception): /;
const WARNING_LINE = /\bWARN(ING)?\b/;

function formatUptime(seconds: number | null | undefined): string {
    if (seconds === null || seconds === undefined) return "—";
    const s = Math.floor(seconds);
    if (s < 60) return `${s}s`;
    if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
    return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

function formatBytes(bytes: number): string {
    return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KiB`;
}

function lineColor(entry: LogEntry): string {
    if (entry.marker) return "text.secondary";
    if (ERROR_LINE.test(entry.line)) return "error.main";
    if (WARNING_LINE.test(entry.line)) return "warning.main";
    return "text.primary";
}

export default function JetsonStatus() {
    const [level, setLevel] = useLocalStorage<ProcessStatusLevel>("jetsonStatusLevel", "warnings");
    const [auto, setAuto] = useLocalStorage<boolean>("jetsonStatusAuto", true);
    const { backendConnected, jetsonConnected, frame, lastFrameAt, logs, skippedLogBytes, clearLogs } =
        useProcessStatus(level, auto);
    const link = linkChip(backendConnected, jetsonConnected);
    const live = backendConnected && jetsonConnected === true;

    // Re-render every second so "updated Xs ago" stays current
    const [now, setNow] = useState(Date.now());
    useEffect(() => {
        const timer = setInterval(() => setNow(Date.now()), 1000);
        return () => clearInterval(timer);
    }, []);

    const sentLevel = frame?.level;
    const lowered =
        frame !== null &&
        PROCESS_STATUS_LEVELS.indexOf(frame.level) < PROCESS_STATUS_LEVELS.indexOf(frame.requested_level);
    const frameAge = lastFrameAt === null ? null : now - lastFrameAt;
    const modules = frame ? Object.entries(frame.modules) : [];
    const showsState = sentLevel !== undefined && sentLevel !== "alive";

    return (
        <Box sx={{ p: 8, width: "100%", minWidth: 0 }}>
            <Stack spacing={3}>
                <Paper sx={{ p: 3 }}>
                    <Stack spacing={2}>
                        <Stack
                            direction="row"
                            alignItems="center"
                            justifyContent="space-between"
                            flexWrap="wrap"
                            gap={2}
                        >
                            <Typography variant="h4" sx={{ fontWeight: "bold" }}>
                                Jetson Status
                            </Typography>
                            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
                                <Tooltip title={link.hint}>
                                    <Chip size="small" label={link.label} color={link.color} />
                                </Tooltip>
                                {frame && live && (
                                    <Tooltip title={ORCHESTRATOR_CHIPS[frame.orchestrator].hint}>
                                        <Chip
                                            size="small"
                                            label={ORCHESTRATOR_CHIPS[frame.orchestrator].label}
                                            color={ORCHESTRATOR_CHIPS[frame.orchestrator].color}
                                        />
                                    </Tooltip>
                                )}
                                {frameAge !== null && (
                                    <Typography
                                        variant="caption"
                                        color={frameAge > LATE_FRAME_MS ? "warning.main" : "text.secondary"}
                                    >
                                        updated {Math.round(frameAge / 1000)}s ago
                                    </Typography>
                                )}
                            </Stack>
                        </Stack>

                        <Stack direction="row" alignItems="center" spacing={3} flexWrap="wrap" useFlexGap>
                            <ToggleButtonGroup
                                exclusive
                                size="small"
                                color="primary"
                                value={level}
                                onChange={(_event, value: ProcessStatusLevel | null) => value && setLevel(value)}
                            >
                                {PROCESS_STATUS_LEVELS.map((option) => (
                                    <ToggleButton key={option} value={option} title={LEVEL_DESCRIPTIONS[option]}>
                                        {LEVEL_LABELS[option]}
                                    </ToggleButton>
                                ))}
                            </ToggleButtonGroup>
                            <Tooltip title="Send less detail while the link to the Jetson is slow, and more again once it recovers">
                                <FormControlLabel
                                    control={
                                        <Switch checked={auto} onChange={(event) => setAuto(event.target.checked)} />
                                    }
                                    label="Lower on slow link"
                                />
                            </Tooltip>
                        </Stack>

                        {lowered && frame && (
                            <Alert severity="warning">
                                Slow link: showing <b>{LEVEL_LABELS[frame.level]}</b> instead of{" "}
                                <b>{LEVEL_LABELS[frame.requested_level]}</b>. More detail returns once the link
                                recovers.
                            </Alert>
                        )}
                    </Stack>
                </Paper>

                <Paper sx={{ p: 3 }}>
                    <Typography variant="h6" sx={{ fontWeight: "bold", mb: 1 }}>
                        Modules
                    </Typography>
                    {modules.length === 0 ? (
                        <Typography color="text.secondary">
                            {live ? "No modules reported yet." : "Waiting for the Jetson."}
                        </Typography>
                    ) : (
                        <TableContainer>
                            <Table size="small">
                                <TableHead>
                                    <TableRow>
                                        <TableCell>Module</TableCell>
                                        <TableCell>Running</TableCell>
                                        <TableCell>State</TableCell>
                                        <TableCell>Uptime</TableCell>
                                        <TableCell>Exit code</TableCell>
                                        <TableCell>Exception</TableCell>
                                    </TableRow>
                                </TableHead>
                                <TableBody>
                                    {modules.map(([name, status]) => (
                                        <ModuleRow
                                            key={name}
                                            name={name}
                                            status={status}
                                            showsState={showsState}
                                            stale={!live || frame?.orchestrator !== "ok"}
                                        />
                                    ))}
                                </TableBody>
                            </Table>
                        </TableContainer>
                    )}
                </Paper>

                <LogPanel
                    logs={logs}
                    skippedLogBytes={skippedLogBytes}
                    clearLogs={clearLogs}
                    moduleNames={modules.map(([name]) => name)}
                    // No hint before the first frame: then nothing is known about the level yet
                    logsSent={sentLevel === undefined || sentLevel === "warnings" || sentLevel === "logs"}
                />
            </Stack>
        </Box>
    );
}

function ModuleRow({
    name,
    status,
    showsState,
    stale,
}: {
    name: string;
    status: ModuleStatus;
    showsState: boolean;
    stale: boolean;
}) {
    const runningColor = status.alive === null ? "default" : status.alive ? "success" : "error";
    return (
        <TableRow sx={{ opacity: stale ? 0.6 : 1 }}>
            <TableCell sx={{ fontFamily: "monospace" }}>{name}</TableCell>
            <TableCell>
                <Chip
                    size="small"
                    variant="outlined"
                    color={runningColor}
                    label={status.alive === null ? "Unknown" : status.alive ? "Running" : "Not running"}
                />
            </TableCell>
            <TableCell>
                {showsState && status.state ? (
                    <Chip size="small" label={status.state} color={STATE_COLORS[status.state] ?? "default"} />
                ) : (
                    "—"
                )}
            </TableCell>
            <TableCell>{showsState ? formatUptime(status.uptime_s) : "—"}</TableCell>
            <TableCell>{showsState ? status.exit_code ?? "—" : "—"}</TableCell>
            <TableCell sx={{ fontFamily: "monospace", color: "error.main", wordBreak: "break-all" }}>
                {showsState ? status.exception ?? "" : ""}
            </TableCell>
        </TableRow>
    );
}

function LogPanel({
    logs,
    skippedLogBytes,
    clearLogs,
    moduleNames,
    logsSent,
}: {
    logs: LogEntry[];
    skippedLogBytes: number;
    clearLogs: () => void;
    moduleNames: string[];
    logsSent: boolean;
}) {
    const [moduleFilter, setModuleFilter] = useState("all");
    const [stream, setStream] = useState<"all" | "out" | "err">("all");
    const scrollRef = useRef<HTMLDivElement>(null);
    // Follow new lines only while scrolled to the bottom, so reading older ones isn't interrupted
    const followRef = useRef(true);

    const shown = logs.filter(
        (entry) =>
            entry.marker ||
            ((moduleFilter === "all" || entry.module === moduleFilter) &&
                (stream === "all" || entry.stream === stream)),
    );

    useLayoutEffect(() => {
        const element = scrollRef.current;
        if (element && followRef.current) {
            element.scrollTop = element.scrollHeight;
        }
    }, [shown.length, moduleFilter, stream]);

    const onScroll = () => {
        const element = scrollRef.current;
        if (element) {
            followRef.current = element.scrollHeight - element.scrollTop - element.clientHeight < 24;
        }
    };

    return (
        <Paper sx={{ p: 3 }}>
            <Stack direction="row" alignItems="center" justifyContent="space-between" flexWrap="wrap" gap={1} mb={1}>
                <Typography variant="h6" sx={{ fontWeight: "bold" }}>
                    Logs
                </Typography>
                <Stack direction="row" spacing={1} alignItems="center">
                    <Select size="small" value={moduleFilter} onChange={(event) => setModuleFilter(event.target.value)}>
                        <MenuItem value="all">All modules</MenuItem>
                        {moduleNames.map((name) => (
                            <MenuItem key={name} value={name}>
                                {name}
                            </MenuItem>
                        ))}
                    </Select>
                    <Select
                        size="small"
                        value={stream}
                        onChange={(event) => setStream(event.target.value as "all" | "out" | "err")}
                    >
                        <MenuItem value="all">stdout + stderr</MenuItem>
                        <MenuItem value="out">stdout</MenuItem>
                        <MenuItem value="err">stderr</MenuItem>
                    </Select>
                    <Button size="small" variant="outlined" onClick={clearLogs} disabled={logs.length === 0}>
                        Clear
                    </Button>
                </Stack>
            </Stack>
            {!logsSent && (
                <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
                    No new log lines at this level: choose Warnings or All logs.
                </Typography>
            )}
            {skippedLogBytes > 0 && (
                <Typography variant="body2" color="warning.main" sx={{ mb: 1 }}>
                    {formatBytes(skippedLogBytes)} of logs skipped: more was written than one update can carry.
                </Typography>
            )}
            <Box
                ref={scrollRef}
                onScroll={onScroll}
                sx={{
                    height: 420,
                    overflowY: "auto",
                    backgroundColor: "background.default",
                    borderRadius: 1,
                    p: 1,
                    fontFamily: "monospace",
                    fontSize: 12,
                }}
            >
                {shown.length === 0 ? (
                    <Typography variant="body2" color="text.secondary" sx={{ fontFamily: "monospace" }}>
                        No log lines yet.
                    </Typography>
                ) : (
                    shown.map((entry) =>
                        entry.marker ? (
                            <Box key={entry.id} sx={{ color: "text.secondary", textAlign: "center", my: 0.5 }}>
                                ── {entry.line} ──
                            </Box>
                        ) : (
                            <Box
                                key={entry.id}
                                sx={{ whiteSpace: "pre-wrap", wordBreak: "break-all", color: lineColor(entry) }}
                            >
                                <Box component="span" sx={{ color: "primary.main" }}>
                                    [{entry.module}]
                                </Box>{" "}
                                {entry.line}
                            </Box>
                        ),
                    )
                )}
            </Box>
        </Paper>
    );
}
