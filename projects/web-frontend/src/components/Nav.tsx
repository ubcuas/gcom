import { CloudQueue, EditLocationAlt, FlightTakeoff } from "@mui/icons-material";
import Home from "@mui/icons-material/Home";
import ImageSearchIcon from "@mui/icons-material/ImageSearch";
import MapIcon from "@mui/icons-material/Map";
import MemoryIcon from "@mui/icons-material/Memory";
import Settings from "@mui/icons-material/Settings";
import VideocamIcon from "@mui/icons-material/Videocam";
import { Paper, Tab, Tabs } from "@mui/material";
import { useEffect, useState } from "react";
import { Link, useRoute } from "wouter";

const linkMap: Record<string, number> = {
    "": 0,
    map: 1,
    "flight-commands": 2,
    queue: 3,
    "webrtc-test": 4,
    "odlc-images": 5,
    "depth-archive": 6,
    "jetson-status": 7,
    settings: 8,
};

export default function Nav() {
    const [_match, params] = useRoute("/:route");
    const [tab, setTab] = useState<number | false>(() => {
        if (params?.route === undefined) {
            return 0;
        }
        return linkMap[params?.route] ?? false;
    });

    useEffect(() => {
        setTab(params?.route === undefined ? 0 : linkMap[params.route] ?? false);
    }, [params?.route]);

    const handleNav = (_event: React.SyntheticEvent, newValue: number) => {
        setTab(newValue);
    };

    return (
        <Paper sx={{}}>
            <Tabs
                orientation="vertical"
                value={tab}
                onChange={handleNav}
                sx={{
                    borderRight: 1,
                    borderColor: "divider",
                    position: "sticky",
                    top: 0,
                    width: 56,
                }}
                indicatorColor="primary"
                textColor="primary"
            >
                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<Home />}
                    href="/"
                    LinkComponent={Link}
                />
                {/* <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<FlightIcon />}
                    href="/telemetry"
                    LinkComponent={Link}
                /> */}

                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<MapIcon />}
                    href="/map"
                    LinkComponent={Link}
                />
                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<FlightTakeoff />}
                    href="/flight-commands"
                    LinkComponent={Link}
                />
                {/* <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label="MPS Queue"
                    href="/mps-queue"
                    LinkComponent={Link}
                /> */}
                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<EditLocationAlt />}
                    href="/queue"
                    LinkComponent={Link}
                />
                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<VideocamIcon />}
                    href="/webrtc-test"
                    LinkComponent={Link}
                />
                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<ImageSearchIcon />}
                    href="/odlc-images"
                    LinkComponent={Link}
                />
                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<CloudQueue />}
                    href="/depth-archive"
                    LinkComponent={Link}
                />
                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<MemoryIcon />}
                    href="/jetson-status"
                    LinkComponent={Link}
                    title="Jetson status"
                />
                <Tab
                    sx={{
                        minWidth: 0,
                    }}
                    label={<Settings />}
                    href="/settings"
                    LinkComponent={Link}
                />
            </Tabs>
        </Paper>
    );
}
