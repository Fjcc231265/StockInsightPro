"""Elapsed / remaining / ETA clock for long searches and report builds."""

from __future__ import annotations

import time
from datetime import datetime, timedelta

import streamlit as st


def format_search_duration(seconds: float) -> str:
    """Format seconds as a compact remaining/elapsed duration."""
    total = max(0, int(round(float(seconds or 0))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


class SearchClock:
    """Live elapsed / remaining / finish-time display."""

    def __init__(self, label: str = "Search") -> None:
        self.label = label
        self.started_at = time.perf_counter()
        self.phase_started_at = self.started_at
        self.phase_name = ""
        self.boxes = st.columns(4)
        self.elapsed_box = self.boxes[0].empty()
        self.remaining_box = self.boxes[1].empty()
        self.finish_box = self.boxes[2].empty()
        self.phase_box = self.boxes[3].empty()
        self.progress = st.progress(0.0, text=f"Starting {label}...")
        self.status = st.empty()
        self._render(elapsed=0.0, remaining=None, phase="Starting", detail="Preparing...")

    def update(
        self,
        *,
        done: int,
        total: int,
        phase: str,
        detail: str,
        remaining_override: float | None = None,
        overall_fraction: float | None = None,
    ) -> None:
        if phase != self.phase_name:
            self.phase_name = phase
            self.phase_started_at = time.perf_counter()
        elapsed = time.perf_counter() - self.started_at
        if remaining_override is not None:
            remaining = max(0.0, float(remaining_override))
        elif done <= 0 or total <= 0:
            remaining = None
        else:
            phase_elapsed = max(time.perf_counter() - self.phase_started_at, 0.001)
            rate = done / phase_elapsed
            remaining = max(0.0, (total - done) / rate) if rate > 0 else None
        fraction = overall_fraction
        if fraction is None:
            fraction = (done / total) if total else 0.0
        self.progress.progress(min(max(float(fraction), 0.0), 1.0), text=phase)
        self.status.caption(detail)
        self._render(elapsed=elapsed, remaining=remaining, phase=phase, detail=detail)

    def finish(self, elapsed: float) -> None:
        self.progress.progress(1.0, text=f"{self.label} complete")
        self.status.caption(f"Finished in {format_search_duration(elapsed)}.")
        self._render(elapsed=elapsed, remaining=0.0, phase="Complete", detail="Finished")

    def _render(self, *, elapsed: float, remaining: float | None, phase: str, detail: str) -> None:
        self.elapsed_box.metric("Elapsed", format_search_duration(elapsed))
        if remaining is None:
            self.remaining_box.metric("Remaining", "Estimating...")
            self.finish_box.metric("ETA", "—")
        else:
            self.remaining_box.metric("Remaining", format_search_duration(remaining))
            finish_at = datetime.now() + timedelta(seconds=max(0.0, remaining))
            self.finish_box.metric("ETA", finish_at.strftime("%H:%M:%S"))
        self.phase_box.metric("Phase", phase)


def progress_clock_callback(clock: SearchClock, *, estimated_steps: int, phase: str):
    """Adapt a progress callback into clock updates with remaining time."""
    state = {"step": 0}
    started = time.perf_counter()

    def _callback(message: str, *args, **kwargs) -> None:
        step = kwargs.get("step")
        total = kwargs.get("total")
        if step is None and args:
            step = args[0] if len(args) > 0 else None
            total = args[1] if len(args) > 1 else total
        if step is None:
            state["step"] += 1
            step = state["step"]
            total = max(int(estimated_steps), int(step))
        else:
            state["step"] = int(step)
        done = max(int(step or 0), 0)
        total_steps = max(int(total or estimated_steps or 1), 1)
        elapsed = max(time.perf_counter() - started, 0.001)
        remaining = None
        if done > 0:
            remaining = max(0.0, (total_steps - done) * (elapsed / done))
        clock.update(
            done=done,
            total=total_steps,
            phase=phase,
            detail=str(message),
            remaining_override=remaining,
        )

    return _callback
