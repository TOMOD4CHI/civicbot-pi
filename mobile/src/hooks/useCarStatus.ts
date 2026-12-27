import { useEffect, useRef, useState } from "react";

import { CarStatus, getStatus } from "../api/carClient";

/** Polls GET /api/status on the car every 2 s. */
export function useCarStatus(host: string, port: number, intervalMs = 2000) {
  const [status, setStatus] = useState<CarStatus | null>(null);
  const seq = useRef({ started: 0, applied: 0 });

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      const mine = ++seq.current.started;
      // a request can take up to 4 s but we poll every 2 s: never let an older answer overwrite a newer one
      const apply = (s: CarStatus | null) => {
        if (!alive || mine < seq.current.applied) return;
        seq.current.applied = mine;
        setStatus(s);
      };
      try {
        apply(await getStatus(host, port));
      } catch {
        apply(null);
      }
    };
    tick();
    const id = setInterval(tick, intervalMs);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [host, port, intervalMs]);

  return status;
}
