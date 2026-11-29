import { Box, Button } from "@mui/material";
import { useState } from "react";
import DebugPanel from "./DebugPanel";

export default function MPSControlSection() {
    const [debugPanelOpen, setDebugPanelOpen] = useState(false);

    return (
        <Box>
            <Button fullWidth variant="outlined" color="info" onClick={() => setDebugPanelOpen(true)}>
                Open Debug Panel
            </Button>
            <DebugPanel open={debugPanelOpen} onClose={() => setDebugPanelOpen(false)} />
        </Box>
    );
}
