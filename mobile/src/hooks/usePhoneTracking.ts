import * as Location from "expo-location";
import { useEffect, useRef } from "react";

import { PhoneFix } from "../api/carClient";

const SEND_PERIOD_MS = 2000;

/**
 * While enabled, watches the phone GPS and hands the latest fix to `send`
 * every 2 s. The car uses it for the live map marker when its own GPS has no
 * fix; it is never saved as a pothole.
 *
 * The fix is re-sent on a timer (not only on change) because iOS only reports
 * movement, and the car forgets a phone position after 10 s.
 */
export function usePhoneTracking(enabled: boolean, send: (fix: PhoneFix) => void) {
  const sendRef = useRef(send);
  useEffect(() => {
    sendRef.current = send;
  }, [send]);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let sub: Location.LocationSubscription | undefined;
    let latest: PhoneFix | null = null;

    (async () => {
      try {
        const { status } = await Location.requestForegroundPermissionsAsync();
        if (status !== "granted" || cancelled) return;
        const s = await Location.watchPositionAsync(
          { accuracy: Location.Accuracy.High, timeInterval: SEND_PERIOD_MS, distanceInterval: 1 },
          (loc) => {
            latest = { lat: loc.coords.latitude, lon: loc.coords.longitude, accuracy: loc.coords.accuracy ?? null };
          },
        );
        if (cancelled) s.remove();
        else sub = s;
      } catch {
        // no location (services off, permission revoked): the car simply has no fallback
      }
    })();

    const timer = setInterval(() => {
      if (latest) sendRef.current(latest);
    }, SEND_PERIOD_MS);

    return () => {
      cancelled = true;
      clearInterval(timer);
      sub?.remove();
    };
  }, [enabled]);
}
