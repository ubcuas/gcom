import { Box, Button, Divider, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { useState } from "react";
import {
    AcmsCommandResult,
    acmsArm,
    acmsPrepareTakeoff,
    acmsRtl,
    acmsSetMode,
    acmsStartMission,
} from "../api/endpoints";
import DroneStatusCard from "../components/DroneStatusCard";
import { openSnackbar } from "../store/slices/appSlice";
import { selectAircraftStatus, setTakeoffWaypoint } from "../store/slices/dataSlice";
import { useAppDispatch, useAppSelector } from "../store/store";
import { extractAxiosError } from "../utils/errorHandling";

const FLIGHT_MODES = ["GUIDED", "AUTO", "LOITER", "STABILIZE", "ALT_HOLD", "RTL", "LAND"];

type LogEntry = { time: string; command: string; success: boolean; message: string };

export default function FlightCommands() {
    const dispatch = useAppDispatch();
    const aircraft = useAppSelector(selectAircraftStatus);
    const [altitude, setAltitude] = useState("10");
    const [mode, setMode] = useState("GUIDED");
    const [busy, setBusy] = useState<string | null>(null);
    const [log, setLog] = useState<LogEntry[]>([]);

    const run = async (command: string, call: () => Promise<AcmsCommandResult>): Promise<boolean> => {
        setBusy(command);
        const result = await call().catch((error) => ({ success: false, message: extractAxiosError(error).message }));
        setBusy(null);
        const message = result.message || (result.success ? "ok" : "failed");
        const entry = { time: new Date().toLocaleTimeString(), command, success: result.success, message };
        setLog((prev) => [entry, ...prev].slice(0, 50));
        dispatch(openSnackbar({ message: `${command}: ${message}`, severity: result.success ? "success" : "error" }));
        return result.success;
    };

    const prepareTakeoff = async () => {
        if (await run("Prepare takeoff", () => acmsPrepareTakeoff(altitudeValue))) {
            const { latitude, longitude } = aircraft;
            dispatch(
                setTakeoffWaypoint({ id: "takeoff", name: "Takeoff", latitude, longitude, altitude: altitudeValue }),
            );
        }
    };

    const altitudeValue = parseFloat(altitude);
    const disabled = busy !== null;

    return (
        <Box sx={{ p: 8, width: "100%", display: "flex", gap: 4, alignItems: "flex-start", flexWrap: "wrap" }}>
            <Stack spacing={3} sx={{ maxWidth: 720, flex: "1 1 480px" }}>
                <Box>
                    <Typography variant="h5">Flight Commands (ACMS)</Typography>
                    <Typography variant="body2" color="text.secondary">
                        Sequence: Prepare takeoff → Append route (Queue page) → GUIDED → Arm → AUTO → Start mission →
                        (later) RTL
                    </Typography>
                </Box>

                <Paper sx={{ p: 3 }} variant="outlined">
                    <Stack spacing={2}>
                        <Stack direction="row" spacing={2} alignItems="center">
                            <TextField
                                size="small"
                                type="number"
                                label="Takeoff altitude (m above home)"
                                value={altitude}
                                onChange={(e) => setAltitude(e.target.value)}
                                sx={{ width: 240 }}
                            />
                            <Button
                                variant="contained"
                                disabled={disabled || !(altitudeValue > 0)}
                                onClick={prepareTakeoff}
                            >
                                Prepare takeoff
                            </Button>
                        </Stack>
                        <Typography variant="caption" color="text.secondary">
                            Replaces the mission with a straight climb from home. Does not arm or fly.
                        </Typography>

                        <Divider />

                        <Stack direction="row" spacing={2} alignItems="center">
                            <TextField
                                select
                                size="small"
                                label="Flight mode"
                                value={mode}
                                onChange={(e) => setMode(e.target.value)}
                                sx={{ width: 240 }}
                            >
                                {FLIGHT_MODES.map((m) => (
                                    <MenuItem key={m} value={m}>
                                        {m}
                                    </MenuItem>
                                ))}
                            </TextField>
                            <Button
                                variant="contained"
                                disabled={disabled}
                                onClick={() => run(`Set mode ${mode}`, () => acmsSetMode(mode))}
                            >
                                Set mode
                            </Button>
                        </Stack>

                        <Divider />

                        <Stack direction="row" spacing={2}>
                            <Button
                                variant="contained"
                                color="error"
                                disabled={disabled}
                                onClick={() => run("Arm", () => acmsArm(true))}
                            >
                                Arm
                            </Button>
                            <Button
                                variant="outlined"
                                disabled={disabled}
                                onClick={() => run("Disarm", () => acmsArm(false))}
                            >
                                Disarm
                            </Button>
                            <Button
                                variant="contained"
                                color="success"
                                disabled={disabled}
                                onClick={() => run("Start mission", acmsStartMission)}
                            >
                                Start mission
                            </Button>
                            <Button
                                variant="contained"
                                color="warning"
                                disabled={disabled}
                                onClick={() => run("RTL", acmsRtl)}
                            >
                                Return to launch
                            </Button>
                        </Stack>
                    </Stack>
                </Paper>

                <Paper sx={{ p: 3 }} variant="outlined">
                    <Typography variant="subtitle1" gutterBottom>
                        Responses {busy && `(waiting on ${busy}…)`}
                    </Typography>
                    {log.length === 0 ? (
                        <Typography variant="body2" color="text.secondary">
                            No commands sent yet.
                        </Typography>
                    ) : (
                        <Stack spacing={0.5}>
                            {log.map((entry, i) => (
                                <Typography
                                    key={i}
                                    variant="body2"
                                    sx={{ fontFamily: "monospace" }}
                                    color={entry.success ? "success.main" : "error.main"}
                                >
                                    [{entry.time}] {entry.command}: {entry.message}
                                </Typography>
                            ))}
                        </Stack>
                    )}
                </Paper>
            </Stack>
            <DroneStatusCard />
        </Box>
    );
}
