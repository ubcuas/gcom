import { Alert, AlertTitle, Box, Button, Pagination, Paper, Stack, Typography } from "@mui/material";
import { useCallback, useEffect, useRef, useState } from "react";
import {
    AcmsDetection,
    AcmsLinkStatus,
    acmsAutonomousPickup,
    getAcmsDetections,
    getAcmsLinkStatus,
    Vec3,
} from "../api/endpoints";
import { socket } from "../api/socket";
import ImageAnnotationOverlay, { BoundingBox } from "../components/ImageAnnotationOverlay";
import { openSnackbar } from "../store/slices/appSlice";
import { useAppDispatch } from "../store/store";
import { extractAxiosError } from "../utils/errorHandling";

// imageSrc is either the backend's image URL (initial load) or a Blob URL made from the JPEG bytes
// of a live detection_confirmed event; Blob URLs are revoked when the detection goes away.
// Only detections ACMS currently tracks are kept: a dropped one (no longer tracked, or evicted) is
// removed from the map along with its image and pickup result.
type DetectionEntry = AcmsDetection & { imageSrc: string; isBlob: boolean };
type PickupResult = { success: boolean; message: string };
type PickupStatus = { detection_id: number; state: string; message: string; time: string };

const MAX_PICKUP_STATUSES = 50;
const PAGE_SIZE = 5;
const noop = () => {};

const revoke = (entry?: DetectionEntry) => {
    if (entry?.isBlob) URL.revokeObjectURL(entry.imageSrc);
};

const formatVec = (v: Vec3) => `(${v.map((c) => c.toFixed(2)).join(", ")})`;

const normalizedBbox = (d: AcmsDetection): BoundingBox => {
    const [x1, y1, x2, y2] = d.bbox;
    return [
        [x1 / d.image_width, y1 / d.image_height],
        [x2 / d.image_width, y2 / d.image_height],
    ];
};

function LinkBanner({ status, socketConnected }: { status: AcmsLinkStatus | null; socketConnected: boolean }) {
    if (!socketConnected) {
        return (
            <Alert severity="error" variant="filled">
                <AlertTitle>GCOM backend not connected</AlertTitle>
                Live detections and link status are unavailable until the backend socket reconnects.
            </Alert>
        );
    }
    if (!status) return <Alert severity="info">ACMS link: loading…</Alert>;
    switch (status.state) {
        case "connected":
            return <Alert severity="success">ACMS link connected ({status.url})</Alert>;
        case "connecting":
            return <Alert severity="info">ACMS link connecting to {status.url}…</Alert>;
        case "disconnected":
            return (
                <Alert severity="warning">
                    <AlertTitle>ACMS link disconnected — retrying</AlertTitle>
                    {status.reason}
                </Alert>
            );
        case "kicked":
            return (
                <Alert severity="error" variant="filled">
                    <AlertTitle>Kicked off ACMS by another GCS client</AlertTitle>
                    Another ground station connected to the aircraft, so this backend was disconnected (code 4001) and
                    will not reconnect. Restart the GCOM backend to take the link back.
                </Alert>
            );
    }
}

/**
 * Detections confirmed by the aircraft's object detection (ACMS), relayed live by the backend.
 * Shown longest-held first, PAGE_SIZE per page. Each card can trigger an autonomous pickup; its
 * progress shows under "Pickup status".
 */
export default function Detections() {
    const dispatch = useAppDispatch();
    const [linkStatus, setLinkStatus] = useState<AcmsLinkStatus | null>(null);
    const [socketConnected, setSocketConnected] = useState(socket.connected);
    const [detections, setDetections] = useState<Map<number, DetectionEntry>>(new Map());
    const [busyId, setBusyId] = useState<number | null>(null);
    const [results, setResults] = useState<Record<number, PickupResult>>({});
    const [pickupStatuses, setPickupStatuses] = useState<PickupStatus[]>([]);
    const [page, setPage] = useState(1);
    // Lets the unmount cleanup revoke whatever Blob URLs are current.
    const detectionsRef = useRef(detections);
    detectionsRef.current = detections;

    useEffect(() => {
        // IDs with a live event since the latest load() started: for those the live state wins over the
        // GET's (possibly stale) copy, so it can neither undo a confirm nor resurrect a dropped detection.
        let loadGeneration = 0;
        let liveDuringLoad = new Set<number>();

        // Fetch the backend's list and replace the map with it (plus live entries since the fetch began).
        const load = () => {
            const generation = ++loadGeneration;
            liveDuringLoad = new Set();
            const live = liveDuringLoad;
            getAcmsDetections()
                .then((list) => {
                    if (generation !== loadGeneration) return; // superseded by a newer load
                    setDetections((prev) => {
                        const next = new Map<number, DetectionEntry>();
                        for (const { image_url, ...d } of list) {
                            if (live.has(d.detection_id)) continue;
                            const old = prev.get(d.detection_id);
                            // Keep the existing entry (and its image) when it's the same detection.
                            next.set(
                                d.detection_id,
                                old && old.received_at === d.received_at
                                    ? old
                                    : { ...d, imageSrc: image_url, isBlob: false },
                            );
                        }
                        for (const id of live) {
                            const entry = prev.get(id);
                            if (entry) next.set(id, entry);
                        }
                        prev.forEach((entry, id) => {
                            if (next.get(id) !== entry) revoke(entry);
                        });
                        pruneResults(next);
                        return next;
                    });
                })
                .catch((error) =>
                    dispatch(
                        openSnackbar({
                            message: `Failed to load detections: ${extractAxiosError(error).message}`,
                            severity: "error",
                        }),
                    ),
                );
        };

        const onConnect = () => {
            setSocketConnected(true);
            getAcmsLinkStatus().then(setLinkStatus).catch(console.error);
            load(); // events emitted while the socket was down were missed
        };
        // Drop pickup results of detections that are gone.
        const pruneResults = (kept: Map<number, DetectionEntry>) =>
            setResults((prev) => {
                const ids = Object.keys(prev).map(Number);
                if (ids.every((id) => kept.has(id))) return prev;
                return Object.fromEntries(ids.filter((id) => kept.has(id)).map((id) => [id, prev[id]]));
            });
        // The backend's ACMS link (re)connected and cleared its store; ACMS is re-sending everything it
        // still tracks.
        const onCleared = () => {
            setDetections((prev) => {
                prev.forEach(revoke);
                return new Map();
            });
            setResults({});
            load();
        };
        const onDisconnect = () => setSocketConnected(false);
        const onConfirmed = (data: AcmsDetection & { image: ArrayBuffer }) => {
            const { image, ...fields } = data;
            const imageSrc = URL.createObjectURL(new Blob([image], { type: "image/jpeg" }));
            liveDuringLoad.add(fields.detection_id);
            setDetections((prev) => {
                const next = new Map(prev);
                revoke(prev.get(fields.detection_id));
                next.set(fields.detection_id, { ...fields, imageSrc, isBlob: true });
                return next;
            });
        };
        // ACMS stopped tracking it (reason "acms") or the backend evicted it (reason "evicted").
        const onDropped = ({ detection_id }: { detection_id: number; reason: string }) => {
            liveDuringLoad.add(detection_id);
            setDetections((prev) => {
                const entry = prev.get(detection_id);
                if (!entry) return prev;
                revoke(entry);
                const next = new Map(prev);
                next.delete(detection_id);
                return next;
            });
            setResults((prev) => {
                if (!(detection_id in prev)) return prev;
                const { [detection_id]: _, ...rest } = prev;
                return rest;
            });
        };
        const onPickupStatus = (data: Omit<PickupStatus, "time">) =>
            setPickupStatuses((prev) =>
                [{ ...data, time: new Date().toLocaleTimeString() }, ...prev].slice(0, MAX_PICKUP_STATUSES),
            );

        socket.on("connect", onConnect);
        socket.on("disconnect", onDisconnect);
        socket.on("acms_link_status", setLinkStatus);
        socket.on("detection_confirmed", onConfirmed);
        socket.on("detection_dropped", onDropped);
        socket.on("detections_cleared", onCleared);
        socket.on("pickup_status", onPickupStatus);
        // The socket may have connected between the first render and registering onConnect above.
        setSocketConnected(socket.connected);

        getAcmsLinkStatus().then(setLinkStatus).catch(console.error);
        load();

        return () => {
            socket.off("connect", onConnect);
            socket.off("disconnect", onDisconnect);
            socket.off("acms_link_status", setLinkStatus);
            socket.off("detection_confirmed", onConfirmed);
            socket.off("detection_dropped", onDropped);
            socket.off("detections_cleared", onCleared);
            socket.off("pickup_status", onPickupStatus);
            detectionsRef.current.forEach(revoke);
        };
    }, [dispatch]);

    const triggerPickup = useCallback(
        async (detectionId: number, target: Vec3) => {
            setBusyId(detectionId);
            let result: PickupResult;
            try {
                result = await acmsAutonomousPickup(detectionId, target);
            } catch (error) {
                result = { success: false, message: extractAxiosError(error).message };
            } finally {
                setBusyId(null);
            }
            const message = result.message || (result.success ? "pickup started" : "pickup failed");
            setResults((prev) => ({ ...prev, [detectionId]: { ...result, message } }));
            dispatch(
                openSnackbar({
                    message: `Pickup ${detectionId}: ${message}`,
                    severity: result.success ? "success" : "error",
                }),
            );
        },
        [dispatch],
    );

    // Longest-held first (received_at is when the backend first saw it).
    const entries = [...detections.values()].sort((a, b) => a.received_at - b.received_at);
    const pageCount = Math.max(1, Math.ceil(entries.length / PAGE_SIZE));
    // Detections leaving can shrink the page count under the current page.
    useEffect(() => {
        if (page > pageCount) setPage(pageCount);
    }, [page, pageCount]);
    const currentPage = Math.min(page, pageCount);
    const pageEntries = entries.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

    return (
        <Box sx={{ p: 4, width: "100%" }}>
            <Stack spacing={3}>
                <Typography variant="h5">Detections (ACMS)</Typography>
                <LinkBanner status={linkStatus} socketConnected={socketConnected} />

                {entries.length === 0 ? (
                    <Typography variant="body2" color="text.secondary">
                        No detections.
                    </Typography>
                ) : (
                    <Stack spacing={2}>
                        <Box
                            sx={{
                                display: "grid",
                                gridTemplateColumns: "repeat(auto-fill, minmax(360px, 1fr))",
                                gap: 2,
                            }}
                        >
                            {pageEntries.map((d) => {
                                const result = results[d.detection_id];
                                return (
                                    <Paper key={d.detection_id} variant="outlined" sx={{ p: 2 }}>
                                        <Stack spacing={1}>
                                            <ImageAnnotationOverlay
                                                imageSrc={d.imageSrc}
                                                annotations={[]}
                                                recordId={String(d.detection_id)}
                                                boundingBox={normalizedBbox(d)}
                                                onAddAnnotation={noop}
                                                onUndo={noop}
                                                onDeleteAnnotation={noop}
                                            />
                                            <Typography variant="subtitle1">
                                                Detection {d.detection_id} · confidence{" "}
                                                {(d.confidence * 100).toFixed(0)}%
                                            </Typography>
                                            <Typography variant="body2" color="text.secondary">
                                                {d.target
                                                    ? `Target ${formatVec(d.target)} m (local ENU)`
                                                    : "No 3D target from ACMS; pickup unavailable"}
                                            </Typography>
                                            <Button
                                                variant="contained"
                                                color="warning"
                                                disabled={busyId !== null || !d.target}
                                                onClick={() => d.target && triggerPickup(d.detection_id, d.target)}
                                            >
                                                {busyId === d.detection_id
                                                    ? "Requesting…"
                                                    : "Trigger autonomous pickup"}
                                            </Button>
                                            {result && (
                                                <Alert severity={result.success ? "success" : "error"}>
                                                    {result.message}
                                                </Alert>
                                            )}
                                        </Stack>
                                    </Paper>
                                );
                            })}
                        </Box>
                        {pageCount > 1 && (
                            <Pagination
                                count={pageCount}
                                page={currentPage}
                                onChange={(_, value) => setPage(value)}
                                sx={{ alignSelf: "center" }}
                            />
                        )}
                    </Stack>
                )}

                <Paper variant="outlined" sx={{ p: 2 }}>
                    <Typography variant="subtitle1" gutterBottom>
                        Pickup status
                    </Typography>
                    {pickupStatuses.length === 0 ? (
                        <Typography variant="body2" color="text.secondary">
                            No pickup status messages yet.
                        </Typography>
                    ) : (
                        <Stack spacing={0.5}>
                            {pickupStatuses.map((s, i) => (
                                <Typography key={i} variant="body2" sx={{ fontFamily: "monospace" }}>
                                    [{s.time}] detection {s.detection_id}: {s.state}
                                    {s.message ? ` — ${s.message}` : ""}
                                </Typography>
                            ))}
                        </Stack>
                    )}
                </Paper>
            </Stack>
        </Box>
    );
}
