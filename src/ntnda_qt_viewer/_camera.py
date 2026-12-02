"""Basic areaDetector camera controls: exposure, modes, image count, acquire."""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from p4p.client.thread import Context, Disconnected
from qtpy.QtCore import QLocale, QObject, Qt, QTimer, Signal
from qtpy.QtGui import QDoubleValidator, QIntValidator, QValidator
from qtpy.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

from ._layouts import _FlowLayout

__all__ = ["CameraCallbacks"]

logger = logging.getLogger(__name__)

DEFAULT_CAM_SUFFIX = "cam1:"
DEFAULT_IMAGE_MODES = ("Single", "Multiple", "Continuous")
DEFAULT_TRIGGER_MODES = ("Internal", "External")

# Keys shared by the PV monitors, the callbacks, set_camera_readbacks and the bar.
EXPOSURE_TIME = "exposure_time"
IMAGE_MODE = "image_mode"
TRIGGER_MODE = "trigger_mode"
NUM_IMAGES = "num_images"
NUM_IMAGES_COUNTER = "num_images_counter"
ACQUIRING = "acquiring"
# Controls the user can set; the image counter is a readback only.
SETPOINT_KEYS = (EXPOSURE_TIME, IMAGE_MODE, TRIGGER_MODE, NUM_IMAGES, ACQUIRING)
READBACK_KEYS = (*SETPOINT_KEYS, NUM_IMAGES_COUNTER)
ENUM_KEYS = (IMAGE_MODE, TRIGGER_MODE)

# areaDetector cam record names: (setpoint, readback).
_CAM_RECORDS: dict[str, tuple[str | None, str]] = {
    EXPOSURE_TIME: ("AcquireTime", "AcquireTime_RBV"),
    IMAGE_MODE: ("ImageMode", "ImageMode_RBV"),
    TRIGGER_MODE: ("TriggerMode", "TriggerMode_RBV"),
    NUM_IMAGES: ("NumImages", "NumImages_RBV"),
    NUM_IMAGES_COUNTER: (None, "NumImagesCounter_RBV"),
    ACQUIRING: ("Acquire", "Acquire_RBV"),
}
_NO_READBACK = "—"
# How long a committed entry waits for its readback before showing it again.
_READBACK_TIMEOUT_MS = 1000


class _Subscription(Protocol):
    def close(self) -> None: ...


@dataclass(frozen=True)
class CameraCallbacks:
    """Setpoint callbacks that drive the camera controls instead of cam PVs.

    Each callback runs on the Qt main thread when the user changes the
    matching control; a control without a callback is disabled. Report the
    camera's actual state back with
    :meth:`NTNDAViewerWidget.set_camera_readbacks`, including
    ``num_images_counter=0`` when a new acquisition starts.

    Parameters
    ----------
    set_exposure_time : callable or None, optional
        Called with the requested exposure time in seconds (``float``).
    set_image_mode : callable or None, optional
        Called with the requested image mode, one of ``image_modes``.
    set_trigger_mode : callable or None, optional
        Called with the requested trigger mode, one of ``trigger_modes``.
    set_num_images : callable or None, optional
        Called with the requested number of images (``int``).
    set_acquire : callable or None, optional
        Called with ``True`` to start acquiring and ``False`` to stop.
    image_modes : sequence of str, optional
        Image modes offered in the selector. The areaDetector modes
        Single, Multiple and Continuous unless given.
    trigger_modes : sequence of str, optional
        Trigger modes offered in the selector. Internal and External, as in
        the areaDetector base driver, unless given.

    Raises
    ------
    ValueError
        If ``image_modes`` or ``trigger_modes`` is empty.
    """

    set_exposure_time: Callable[[float], object] | None = None
    set_image_mode: Callable[[str], object] | None = None
    set_trigger_mode: Callable[[str], object] | None = None
    set_num_images: Callable[[int], object] | None = None
    set_acquire: Callable[[bool], object] | None = None
    image_modes: tuple[str, ...] = DEFAULT_IMAGE_MODES
    trigger_modes: tuple[str, ...] = DEFAULT_TRIGGER_MODES

    def __post_init__(self) -> None:
        for name in ("image_modes", "trigger_modes"):
            # Accept any sequence (e.g. a list) but store a hashable tuple.
            modes = tuple(getattr(self, name))
            if not modes:
                raise ValueError(f"{name} must not be empty")
            object.__setattr__(self, name, modes)

    def callback_for(self, key: str) -> Callable[[object], object] | None:
        """Return the setpoint callback for a camera control key."""
        callbacks: dict[str, Callable[..., object] | None] = {
            EXPOSURE_TIME: self.set_exposure_time,
            IMAGE_MODE: self.set_image_mode,
            TRIGGER_MODE: self.set_trigger_mode,
            NUM_IMAGES: self.set_num_images,
            ACQUIRING: self.set_acquire,
        }
        return callbacks[key]

    def choices(self) -> dict[str, tuple[str, ...]]:
        """Options for each enum control, keyed like the readbacks."""
        return {IMAGE_MODE: self.image_modes, TRIGGER_MODE: self.trigger_modes}


class _CameraControlsBar(QWidget):
    """Camera setpoint inputs that show their readbacks, plus Acquire/Stop.

    Each input displays its readback unless the user is editing it, and
    names the readback in its tooltip. The inputs wrap onto more lines only
    in narrow windows; the toggle stays at the right edge, under the
    viewer's Connect/Disconnect.
    """

    # (key, value) for a user-requested setpoint change.
    setpoint_requested = Signal(str, object)

    def __init__(
        self, choices: Mapping[str, Sequence[str]], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._acquiring = False
        self._last_readbacks: dict[str, str | None] = {}
        digit_width = self.fontMetrics().horizontalAdvance("0")

        exposure_validator = QDoubleValidator(0.0, 1e9, 6)
        exposure_validator.setLocale(QLocale.c())
        self._edits: dict[str, QLineEdit] = {
            EXPOSURE_TIME: self._make_edit(EXPOSURE_TIME, exposure_validator),
            NUM_IMAGES: self._make_edit(NUM_IMAGES, QIntValidator(1, 2**31 - 1)),
        }
        self._edits[EXPOSURE_TIME].setFixedWidth(9 * digit_width)
        self._edits[NUM_IMAGES].setFixedWidth(7 * digit_width)

        self._combos: dict[str, QComboBox] = {}
        for key in ENUM_KEYS:
            combo = QComboBox()
            combo.addItems(list(choices.get(key, ())))
            combo.setCurrentIndex(-1)  # blank until a readback arrives
            combo.activated.connect(functools.partial(self._on_combo_activated, key))
            self._combos[key] = combo

        self._acquire_btn = QPushButton()
        self._acquire_btn.setToolTip("Start or stop camera acquisition")
        self._acquire_btn.clicked.connect(self._on_acquire_clicked)
        # Size for the wider label so toggling doesn't shift the layout.
        self._acquire_btn.setText("Acquire")
        self._acquire_btn.setMinimumWidth(self._acquire_btn.sizeHint().width())
        self._show_acquiring(False)

        self._controls: dict[str, QWidget] = {
            **self._edits,
            **self._combos,
            ACQUIRING: self._acquire_btn,
        }
        for key in self._edits.keys() | self._combos.keys():
            self._show_readback_tooltip(key, None)

        # Fixed-height rows keep labels and inputs aligned when groups wrap.
        row_height = max(
            w.sizeHint().height()
            for w in (self._edits[EXPOSURE_TIME], self._combos[IMAGE_MODE])
        )
        groups = QWidget(self)
        flow = _FlowLayout(groups, margin=0, hspacing=12, vspacing=4)
        for label, key in (
            ("Exposure (s)", EXPOSURE_TIME),
            ("Mode", IMAGE_MODE),
            ("Trigger", TRIGGER_MODE),
            ("Images", NUM_IMAGES),
        ):
            group = QWidget(groups)
            group.setFixedHeight(row_height)
            group_layout = QHBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(4)
            group_layout.addWidget(QLabel(label))
            group_layout.addWidget(self._controls[key])
            flow.addWidget(group)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.addWidget(groups, 1)
        layout.addWidget(self._acquire_btn, 0, Qt.AlignmentFlag.AlignTop)

    def _make_edit(self, key: str, validator: QValidator) -> QLineEdit:
        edit = QLineEdit()
        validator.setParent(edit)
        edit.setValidator(validator)
        edit.setPlaceholderText(_NO_READBACK)
        edit.editingFinished.connect(functools.partial(self._on_edit_finished, key))
        return edit

    def set_controls_enabled(self, enabled: Mapping[str, bool]) -> None:
        for key, is_enabled in enabled.items():
            self._controls[key].setEnabled(is_enabled)

    def set_choices(self, key: str, choices: Sequence[str]) -> None:
        """Replace the options of an enum control, keeping the selection."""
        combo = self._combos[key]
        current = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(list(choices))
        combo.setCurrentIndex(combo.findText(current))
        combo.blockSignals(False)

    def update_readbacks(self, values: Mapping[str, object]) -> None:
        """Show new setpoint readbacks; ``None`` marks a readback as unknown."""
        for key, value in values.items():
            if key == ACQUIRING:
                self._show_acquiring(bool(value))
                continue
            if key not in self._controls:
                raise ValueError(f"Unknown camera readback {key!r}")
            text: str | None
            if value is None:
                text = None
            elif key == EXPOSURE_TIME:
                text = f"{float(value):g}"  # type: ignore[arg-type]
            elif key == NUM_IMAGES:
                text = str(int(value))  # type: ignore[call-overload]
            else:
                text = str(value)
            self._last_readbacks[key] = text
            self._show_readback_tooltip(key, text)
            self._show_last_readback(key)

    def clear_readbacks(self) -> None:
        self.update_readbacks(dict.fromkeys(SETPOINT_KEYS))

    def _show_last_readback(self, key: str) -> None:
        text = self._last_readbacks.get(key)
        if key in self._edits:
            edit = self._edits[key]
            # Never overwrite what the user is typing.
            if not edit.isModified() and edit.text() != (text or ""):
                edit.setText(text or "")
        else:
            # Dropdowns follow even with focus, which they keep after a pick.
            combo = self._combos[key]
            if not combo.view().isVisible():
                combo.blockSignals(True)
                combo.setCurrentIndex(-1 if text is None else combo.findText(text))
                combo.blockSignals(False)

    def _show_readback_tooltip(self, key: str, text: str | None) -> None:
        self._controls[key].setToolTip(f"Readback: {text or 'unknown'}")

    def _show_acquiring(self, acquiring: bool) -> None:
        self._acquiring = acquiring
        self._acquire_btn.setText("Stop" if acquiring else "Acquire")

    def _on_edit_finished(self, key: str) -> None:
        edit = self._edits[key]
        if not edit.isModified() or not edit.hasAcceptableInput():
            return
        edit.setModified(False)
        value = float(edit.text()) if key == EXPOSURE_TIME else int(edit.text())
        self.setpoint_requested.emit(key, value)
        # A rejected write may never update the readback; show it again then.
        QTimer.singleShot(
            _READBACK_TIMEOUT_MS, functools.partial(self._show_last_readback, key)
        )

    def _on_combo_activated(self, key: str, index: int) -> None:
        self.setpoint_requested.emit(key, self._combos[key].itemText(index))

    def _on_acquire_clicked(self) -> None:
        self.setpoint_requested.emit(ACQUIRING, not self._acquiring)


class _CameraPVs(QObject):
    """Monitors areaDetector cam readbacks and writes setpoints over PVAccess."""

    # dict of readback key -> value (None when its PV disconnects)
    readbacks_changed = Signal(object)
    # (key, list of choice names) when the IOC reports an enum's choices
    choices_changed = Signal(str, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._ctxt: Context | None = None
        self._subscriptions: list[_Subscription] = []
        self._prefix = ""
        self._choices: dict[str, tuple[str, ...]] = {}

    @property
    def active(self) -> bool:
        return self._ctxt is not None

    def start(self, prefix: str) -> None:
        """Monitor the readbacks of the cam records under ``prefix``."""
        self.stop()
        self._prefix = prefix
        self._ctxt = Context("pva")
        for key, (_setpoint, readback) in _CAM_RECORDS.items():
            self._subscriptions.append(
                self._ctxt.monitor(
                    f"{prefix}{readback}",
                    functools.partial(self._on_update, key),
                    notify_disconnect=True,
                )
            )
        logger.info("Monitoring camera PVs under %s", prefix)

    def stop(self) -> None:
        if self._ctxt is None:
            return
        for subscription in self._subscriptions:
            subscription.close()
        self._subscriptions.clear()
        self._ctxt.close()
        self._ctxt = None
        logger.debug("Stopped monitoring camera PVs under %s", self._prefix)

    def put(self, key: str, value: object) -> None:
        setpoint = _CAM_RECORDS[key][0]
        if self._ctxt is None or setpoint is None:
            return
        channel = f"{self._prefix}{setpoint}"
        choices = self._choices.get(key, ())
        if value in choices:
            # Write enums by index; p4p can only map strings once it has choices.
            value = choices.index(str(value))
        elif key == ACQUIRING:
            value = int(bool(value))
        try:
            # Don't wait: a put to Acquire completes only when acquisition ends.
            self._ctxt.put(channel, value, wait=False)
        except Exception:
            logger.exception("Failed to write %s=%s", channel, value)

    def _on_update(self, key: str, value: object) -> None:
        """Called from a p4p worker thread on each readback update."""
        channel = f"{self._prefix}{_CAM_RECORDS[key][1]}"
        if isinstance(value, Disconnected):
            logger.warning("Camera PV %s disconnected", channel)
            self.readbacks_changed.emit({key: None})
            return
        if isinstance(value, Exception):
            logger.error("Monitor error on %s: %s", channel, value)
            return
        try:
            readback: object
            if key == EXPOSURE_TIME:
                readback = float(value)  # type: ignore[arg-type]
            elif key in (NUM_IMAGES, NUM_IMAGES_COUNTER):
                readback = int(value)  # type: ignore[call-overload]
            elif key == ACQUIRING:
                readback = bool(int(value))  # type: ignore[call-overload]
            else:
                choices = _enum_choices(value)
                if choices and choices != self._choices.get(key):
                    self._choices[key] = choices
                    self.choices_changed.emit(key, list(choices))
                index = int(value)  # type: ignore[call-overload]
                readback = choices[index] if 0 <= index < len(choices) else str(value)
        except Exception:
            logger.exception("Unexpected value from %s: %r", channel, value)
            return
        self.readbacks_changed.emit({key: readback})


def _enum_choices(value: object) -> tuple[str, ...]:
    """Choices of an NTEnum monitor value, or ``()`` if it has none."""
    raw = getattr(value, "raw", None)
    try:
        return tuple(str(c) for c in raw["value.choices"])  # type: ignore[index]
    except Exception:
        return ()
