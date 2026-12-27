// Maps the car's detector status (GET /api/status -> detector) to one status chip.
// Pure function (no React Native imports) so it can be tested with `npm test`.

export type DetectorStatus = {
  name: string;
  active: boolean;
  reports: number;
  state?: string; // off | clear | candidate | confirmed | error
  action?: string | null; // cruise | slow | stop
  reason?: string;
  fps?: number;
};

export type Tone = "ok" | "warn" | "danger" | "muted";

const withFps = (label: string, fps: number | undefined) =>
  typeof fps === "number" && Number.isFinite(fps) && fps > 0 ? `${label} · ${fps.toFixed(1)} fps` : label;

export function visionChip(d: DetectorStatus | undefined): { label: string; tone: Tone } | null {
  if (!d) return null; // older car software without detector details
  if (!d.active) return { label: "Vision off", tone: "muted" };
  switch (d.state) {
    case "clear":
      return { label: withFps("Vision OK", d.fps), tone: "ok" };
    case "candidate":
      return { label: withFps("Possible pothole", d.fps), tone: "warn" };
    case "confirmed":
      return { label: withFps("Pothole confirmed", d.fps), tone: "danger" };
    case "error":
      return { label: d.reason?.startsWith("vision stalled") ? "Vision stalled" : "Vision error", tone: "danger" };
    default:
      return { label: "Vision starting", tone: "muted" }; // active but no frame processed yet, or unknown
  }
}
