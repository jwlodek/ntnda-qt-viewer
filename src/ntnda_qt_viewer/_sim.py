"""Synthetic frames and a simulated camera for exercising the viewer without an IOC."""

from __future__ import annotations

import logging
from collections.abc import Callable

import numpy as np
from qtpy.QtCore import QTimer

from ._camera import DEFAULT_IMAGE_MODES, CameraCallbacks

__all__ = ["SIM_PATTERNS", "FrameSimulator", "SimulatedCamera"]

logger = logging.getLogger(__name__)

SIM_PATTERNS = ("gradient", "noise", "spot", "checkerboard", "rings")


class FrameSimulator:
    """Produce animated test frames of a fixed shape and format.

    Parameters
    ----------
    pattern : str
        One of ``SIM_PATTERNS``.
    shape : tuple of int
        ``(rows, cols)`` of each frame.
    color : bool, optional
        Produce ``(rows, cols, 3)`` uint8 RGB frames instead of uint16 mono.
    """

    def __init__(
        self, pattern: str, shape: tuple[int, int], color: bool = False
    ) -> None:
        if pattern not in SIM_PATTERNS:
            raise ValueError(f"pattern must be one of {SIM_PATTERNS}, got {pattern!r}")
        rows, cols = shape
        if rows <= 0 or cols <= 0:
            raise ValueError(f"shape must be positive, got {shape!r}")
        self._pattern = pattern
        self._rows, self._cols = rows, cols
        self._color = color
        self._yy, self._xx = np.mgrid[0:rows, 0:cols].astype(np.float32)
        self._rng = np.random.default_rng()
        self._frame = 0

    def next_frame(self) -> np.ndarray:
        """Return the next frame of the animation."""
        t = self._frame / 20.0
        self._frame += 1
        values = self._normalized(t)
        if self._color:
            rgb = np.stack(
                [values, np.roll(values, self._cols // 3, axis=1), 1.0 - values],
                axis=-1,
            )
            return (rgb * 255).astype(np.uint8)
        return (values * 65535).astype(np.uint16)

    def _normalized(self, t: float) -> np.ndarray:
        """Pattern values in [0, 1] at time ``t``."""
        rows, cols, yy, xx = self._rows, self._cols, self._yy, self._xx
        small = min(rows, cols)
        if self._pattern == "gradient":
            ramp = xx / max(cols - 1, 1) + yy / max(rows - 1, 1)
            return (ramp / 2 + 0.05 * t) % 1.0
        if self._pattern == "noise":
            return self._rng.random((rows, cols), dtype=np.float32)
        if self._pattern == "spot":
            cy = rows / 2 + rows / 4 * np.sin(t)
            cx = cols / 2 + cols / 4 * np.cos(t)
            sigma = max(small / 10, 1.0)
            spot = np.exp(-((yy - cy) ** 2 + (xx - cx) ** 2) / (2 * sigma**2))
            noise = 0.05 * self._rng.random((rows, cols), dtype=np.float32)
            return np.clip(spot + noise, 0.0, 1.0)
        if self._pattern == "checkerboard":
            size = max(small // 8, 1)
            offset = int(t * size) % (2 * size)
            return (((xx + offset) // size + yy // size) % 2).astype(np.float32)
        # rings
        r = np.hypot(yy - rows / 2, xx - cols / 2)
        period = max(small / 10, 1.0)
        return 0.5 + 0.5 * np.sin(2 * np.pi * (r / period - t))


class SimulatedCamera:
    """Acquire frames from a :class:`FrameSimulator` like an areaDetector cam.

    Frames are produced on a Qt timer whose period is the exposure time.
    In ``"Single"`` and ``"Multiple"`` image mode acquisition stops after
    one and ``num_images`` frames; ``"Continuous"`` runs until stopped. The
    image counter restarts at 0 with every acquisition. Only internal
    triggering is simulated.

    Parameters
    ----------
    simulator : FrameSimulator
        Source of the frames.
    exposure_time : float, optional
        Initial exposure time (frame period) in seconds. Default ``0.05``.
    """

    TRIGGER_MODES = ("Internal",)

    def __init__(self, simulator: FrameSimulator, exposure_time: float = 0.05) -> None:
        self._simulator = simulator
        self._timer = QTimer()
        self._timer.timeout.connect(self._acquire_frame)
        self._frame_callbacks: list[Callable[[np.ndarray], object]] = []
        self._readback_callbacks: list[Callable[..., object]] = []
        self._image_mode = "Continuous"
        self._trigger_mode = self.TRIGGER_MODES[0]
        self._num_images = 1
        self._num_images_counter = 0
        self._acquiring = False
        self._exposure_time = 0.0
        self.set_exposure_time(exposure_time)

    @property
    def acquiring(self) -> bool:
        return self._acquiring

    def subscribe(self, callback: Callable[[np.ndarray], object]) -> None:
        """Call ``callback(frame)`` for every acquired frame."""
        self._frame_callbacks.append(callback)

    def subscribe_readbacks(self, callback: Callable[..., object]) -> None:
        """Call ``callback(**state)`` now and whenever the camera state changes.

        ``state`` has the keyword arguments of
        :meth:`NTNDAViewerWidget.set_camera_readbacks`.
        """
        self._readback_callbacks.append(callback)
        callback(**self._readbacks())

    def camera_callbacks(self) -> CameraCallbacks:
        """Setpoint callbacks for :class:`NTNDAViewerWidget` camera controls."""
        return CameraCallbacks(
            set_exposure_time=self.set_exposure_time,
            set_image_mode=self.set_image_mode,
            set_trigger_mode=self.set_trigger_mode,
            set_num_images=self.set_num_images,
            set_acquire=self.set_acquire,
            trigger_modes=self.TRIGGER_MODES,
        )

    def set_exposure_time(self, seconds: float) -> None:
        self._exposure_time = max(float(seconds), 0.001)
        self._timer.setInterval(max(1, round(self._exposure_time * 1000)))
        self._publish()

    def set_image_mode(self, mode: str) -> None:
        if mode not in DEFAULT_IMAGE_MODES:
            raise ValueError(f"mode must be one of {DEFAULT_IMAGE_MODES}, got {mode!r}")
        self._image_mode = mode
        self._publish()

    def set_trigger_mode(self, mode: str) -> None:
        if mode not in self.TRIGGER_MODES:
            raise ValueError(f"mode must be one of {self.TRIGGER_MODES}, got {mode!r}")
        self._trigger_mode = mode
        self._publish()

    def set_num_images(self, count: int) -> None:
        self._num_images = max(int(count), 1)
        self._publish()

    def set_acquire(self, acquire: bool) -> None:
        if acquire and not self._acquiring:
            self._num_images_counter = 0
            self._timer.start()
        elif not acquire:
            self._timer.stop()
        if self._acquiring != acquire:
            logger.info("Simulated camera %s", "acquiring" if acquire else "stopped")
        self._acquiring = acquire
        self._publish()

    def _acquire_frame(self) -> None:
        frame = self._simulator.next_frame()
        self._num_images_counter += 1
        for callback in self._frame_callbacks:
            callback(frame)
        target = {"Single": 1, "Multiple": self._num_images}.get(self._image_mode)
        if target is not None and self._num_images_counter >= target:
            self.set_acquire(False)
        else:
            self._publish()

    def _readbacks(self) -> dict[str, object]:
        return {
            "exposure_time": self._exposure_time,
            "image_mode": self._image_mode,
            "trigger_mode": self._trigger_mode,
            "num_images": self._num_images,
            "num_images_counter": self._num_images_counter,
            "acquiring": self._acquiring,
        }

    def _publish(self) -> None:
        for callback in self._readback_callbacks:
            callback(**self._readbacks())
