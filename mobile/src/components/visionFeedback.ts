// What the operator needs to know about the car's vision system, derived from GET /api/status.
// Pure functions (no React Native imports) so `npm test` can run them.

export type DriveStatus = { limit?: number; limit_reason?: string };
export type OverlayStatus = { available: boolean; enabled: boolean };

/**
 * A confirmed pothole = the car's report counter went up. The first status after connecting only sets the baseline,
 * a lower count means the car restarted (new baseline, no event), and a jump of several reports is still one event.
 * A status without a count (old car software, or the car is gone) never fires and keeps the baseline.
 */
export function reportDelta(prev: number | null, cur: number | undefined): { next: number | null; fresh: boolean } {
  if (typeof cur !== "number" || !Number.isFinite(cur)) return { next: prev, fresh: false };
  if (prev === null || cur < prev) return { next: cur, fresh: false };
  return { next: cur, fresh: cur > prev };
}

/**
 * Why is the car slower than the operator asked? Based on the limit actually applied to the wheels.
 * A calibrated car with speed control always runs below 1 (its standing speed cap), so while the detector says
 * "cruise" there is nothing to explain; only a slow / stop decision (or a fail-safe stop) is shown.
 */
export function limitBanner(
  drive: DriveStatus | undefined,
  action?: string | null,
): { text: string; tone: "warn" | "danger" } | null {
  const limit = drive?.limit;
  if (typeof limit !== "number" || !Number.isFinite(limit) || limit >= 1) return null;
  if (action === "cruise") return null;
  const reason = drive?.limit_reason ? `: ${drive.limit_reason}` : "";
  if (limit <= 0) return { text: `Stopped by vision${reason}`, tone: "danger" };
  return { text: `Slowed by vision to ${Math.round(limit * 100)} %${reason}`, tone: "warn" };
}

/** The overlay value to send to the car, or null when there is nothing to do (already matches, or the car has none). */
export function overlayToSend(want: boolean, car: OverlayStatus | undefined): boolean | null {
  if (!car || !car.available) return null;
  return car.enabled === want ? null : want;
}
