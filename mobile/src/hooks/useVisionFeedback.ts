import * as Haptics from "expo-haptics";
import { useEffect, useRef, useState } from "react";

import { CarStatus, setOverlay } from "../api/carClient";
import { limitBanner, overlayToSend, reportDelta } from "../components/visionFeedback";

const CONFIRMED_MS = 4000;

/**
 * Operator feedback from the car's status: a "pothole confirmed" flag (with a buzz) that lasts a few seconds,
 * and the banner explaining why the car is slower than asked.
 */
export function useVisionFeedback(status: CarStatus | null) {
  const [confirmed, setConfirmed] = useState(false);
  const baseline = useRef<number | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    if (status === null) {
      baseline.current = null;               // the car is gone: the next status only sets a new baseline
      return;
    }
    const r = reportDelta(baseline.current, status.detector?.reports);
    baseline.current = r.next;
    if (r.fresh) {
      setConfirmed(true);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => {});
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setConfirmed(false), CONFIRMED_MS);
    }
  }, [status]);

  useEffect(() => () => clearTimeout(timer.current), []);

  return { confirmed, limit: status ? limitBanner(status.drive) : null };
}

/** Sends the operator's overlay choice to the car whenever the car shows something else (also after a car restart). */
export function useOverlaySync(host: string, port: number, want: boolean, status: CarStatus | null) {
  const inFlight = useRef(false);
  useEffect(() => {
    const value = overlayToSend(want, status?.overlay);
    if (value === null || inFlight.current) return;
    inFlight.current = true;
    setOverlay(host, port, value)
      .catch(() => {})                       // retried with the next status poll (every 2 s)
      .finally(() => {
        inFlight.current = false;
      });
  }, [host, port, want, status]);
}
