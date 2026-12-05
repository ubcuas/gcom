import { z } from "zod";

/**
 * Frames from the Jetson's process status stream (`/ws/status` on ACMS's gcs_commands_server),
 * relayed unchanged by web-backend (src/acms/process_status.py) as the `acms_process_status` event.
 * Protocol: docs/gcs_process_status.md in aircraft_central_management_system.
 */

// Least to most detail; each level includes everything in the ones before it
export const PROCESS_STATUS_LEVELS = ["alive", "state", "warnings", "logs"] as const;
export const ProcessStatusLevelSchema = z.enum(PROCESS_STATUS_LEVELS);
export type ProcessStatusLevel = z.infer<typeof ProcessStatusLevelSchema>;

// `alive` is always there; the rest only from the `state` level up
const ModuleStatusSchema = z.object({
    alive: z.boolean().nullable(),
    state: z.string().nullable().optional(),
    uptime_s: z.number().nullable().optional(),
    exit_code: z.number().int().nullable().optional(),
    exception: z.string().nullable().optional(),
});
export type ModuleStatus = z.infer<typeof ModuleStatusSchema>;

const LogLineSchema = z.object({
    module: z.string(),
    stream: z.enum(["out", "err"]),
    line: z.string(),
});
export type LogLine = z.infer<typeof LogLineSchema>;

export const ProcessStatusFrameSchema = z.object({
    type: z.literal("process_status"),
    seq: z.number().int(),
    // The level this frame was built at; lower than `requested_level` while the link is slow
    level: ProcessStatusLevelSchema,
    requested_level: ProcessStatusLevelSchema,
    auto: z.boolean(),
    // "stale": main.py stopped updating its status file, so the module states are its last known ones
    orchestrator: z.enum(["ok", "stale", "missing"]),
    modules: z.record(z.string(), ModuleStatusSchema),
    // Only at the `warnings` and `logs` levels
    logs: z.array(LogLineSchema).optional(),
    skipped_log_bytes: z.number().int().optional(),
});
export type ProcessStatusFrame = z.infer<typeof ProcessStatusFrameSchema>;
