"""
Decision rules: turn the confirmer's state into a speed limit for the car.

    no frame for FRAME_TIMEOUT_S        -> STOP (vision is blind)
    newly confirmed pothole             -> STOP for STOP_HOLD_S, report it once
    candidate (or confirmed still seen) -> SLOW (cap x SLOW_FACTOR)
    otherwise                           -> CRUISE (cap)
`limit` multiplies the driver's command after the speed cap
(cap = SPEED_CAP_MPS / SPEED_AT_FULL_CMD_MPS), so vision can only make the
car slower than the driver asks, never faster.
"""
from __future__ import annotations

from dataclasses import dataclass, field

STOP, SLOW, CRUISE = "stop", "slow", "cruise"


@dataclass
class Decision:
    action: str
    limit: float                                  # 0..1 multiplier on the drive command
    reason: str
    report: list = field(default_factory=list)    # tracks to report now (newly confirmed)


class DecisionPolicy:
    def __init__(self, slow_factor: float = 0.5, frame_timeout_s: float = 1.0, stop_hold_s: float = 2.0,
                 speed_cap_mps: float = 0.2, speed_at_full_cmd_mps: float | None = None):
        if not 0 <= slow_factor <= 1:
            raise ValueError("slow_factor must be in [0, 1]")
        self.slow_factor = slow_factor
        self.frame_timeout_s = frame_timeout_s
        self.stop_hold_s = stop_hold_s
        # without the duty->speed calibration the cap cannot be computed: stay at the driver's
        # own limit and let the caller warn (see vision_config.SPEED_AT_FULL_CMD_MPS)
        self.cap = 1.0 if not speed_at_full_cmd_mps else min(1.0, speed_cap_mps / speed_at_full_cmd_mps)
        self.last_frame_t: float | None = None
        self.last_state = "clear"
        self.stop_until = float("-inf")

    def on_frame(self, result, now: float) -> Decision:
        """Call once per processed frame with the confirmer's FrameResult."""
        self.last_frame_t = now
        self.last_state = result.state
        if result.newly_confirmed:
            self.stop_until = now + self.stop_hold_s
            return Decision(STOP, 0.0, "pothole confirmed", list(result.newly_confirmed))
        return self.tick(now)

    def tick(self, now: float) -> Decision:
        """Current limit; call it periodically even when no frame arrives."""
        if self.last_frame_t is None or now - self.last_frame_t > self.frame_timeout_s:
            return Decision(STOP, 0.0, "no camera frames")
        if now < self.stop_until:
            return Decision(STOP, 0.0, "holding stop after a confirmed pothole")
        if self.last_state in ("candidate", "confirmed"):
            return Decision(SLOW, self.cap * self.slow_factor, f"{self.last_state} in view")
        return Decision(CRUISE, self.cap, "clear")
