"""Basic camera controls: exposure, modes, image count, acquire."""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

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

from ._epics import _EpicsClient, _Subscription, enum_choices, is_disconnect
from ._layouts import _FlowLayout

__all__ = ["CameraControls", "CameraPV"]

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

_NO_READBACK = "—"
# How long a committed entry waits for its readback before showing it again.
_READBACK_TIMEOUT_MS = 1000


@dataclass(frozen=True)
class CameraPV:
    """A setpoint PV and the PV that reads it back.

    Both names are suffixes appended to the viewer's prefix, like the image
    and ROI PVs, so changing the prefix moves every PV together.

    Parameters
    ----------
    setpoint : str
        Suffix of the PV written when the control changes.
    readback : str or None, optional
        Suffix of the PV monitored to show the current value. Defaults to
        ``setpoint``, for PVs that are written and read back directly.
    """

    setpoint: str
    readback: str | None = None

    def __post_init__(self) -> None:
        if self.readback is None:
            object.__setattr__(self, "readback", self.setpoint)

    @property
    def readback_pv(self) -> str:
        """The readback PV name (``readback``, never ``None``)."""
        return self.readback or self.setpoint

    def with_prefix(self, prefix: str) -> CameraPV:
        """The full PV names under ``prefix``."""
        return CameraPV(f"{prefix}{self.setpoint}", f"{prefix}{self.readback_pv}")


# A control's source: a setpoint callback, PVs, or None to hide it.
CameraSource = Callable[..., object] | CameraPV | None


@dataclass(frozen=True)
class CameraControls:
    """Where each camera control gets and sends its values.

    Each control can be backed by a setpoint callback or by PVs, mixed
    freely; a control left as ``None`` is hidden. A PV-backed control
    writes its setpoint PV and shows its monitored readback PV, over
    PVAccess or Channel Access as the viewer's ``use_ca`` selects, while the
    viewer is connected. A callback runs on the Qt main thread when the user
    changes the control; report the result with
    :meth:`NTNDAViewerWidget.set_camera_readbacks`. PV names are suffixes
    appended to the viewer's prefix, and a plain string is shorthand for
    ``CameraPV(string)``. :meth:`for_area_detector` gives the standard
    areaDetector cam PVs, which the viewer uses by default.

    Parameters
    ----------
    exposure_time : callable, CameraPV, str or None, optional
        Exposure time in seconds; a callback gets a ``float``.
    image_mode : callable, CameraPV, str or None, optional
        Image mode; a callback gets one of ``image_modes``.
    trigger_mode : callable, CameraPV, str or None, optional
        Trigger mode; a callback gets one of ``trigger_modes``.
    num_images : callable, CameraPV, str or None, optional
        Number of images per acquisition; a callback gets an ``int``.
    acquire : callable, CameraPV, str or None, optional
        Acquire/Stop toggle; a callback gets ``True`` to start acquiring and
        ``False`` to stop. Its readback is the acquire state shown in the
        status bar.
    num_images_counter : CameraPV, str or None, optional
        PV counting the images acquired so far, shown in the status bar.
        Only its readback is used. With ``None``, report the count with
        :meth:`NTNDAViewerWidget.set_camera_readbacks` instead, resetting it
        to 0 when an acquisition starts.
    image_modes : sequence of str, optional
        Options for a callback-backed image mode. PV-backed enums take their
        options from the IOC. Single, Multiple and Continuous unless given.
    trigger_modes : sequence of str, optional
        Options for a callback-backed trigger mode. Internal and External
        unless given.

    Raises
    ------
    ValueError
        If ``image_modes`` or ``trigger_modes`` is empty, or
        ``num_images_counter`` is a callback.
    """

    exposure_time: CameraSource | str = None
    image_mode: CameraSource | str = None
    trigger_mode: CameraSource | str = None
    num_images: CameraSource | str = None
    acquire: CameraSource | str = None
    num_images_counter: CameraPV | str | None = None
    image_modes: tuple[str, ...] = DEFAULT_IMAGE_MODES
    trigger_modes: tuple[str, ...] = DEFAULT_TRIGGER_MODES

    def __post_init__(self) -> None:
        for name in ("image_modes", "trigger_modes"):
            # Accept any sequence (e.g. a list) but store a hashable tuple.
            modes = tuple(getattr(self, name))
            if not modes:
                raise ValueError(f"{name} must not be empty")
            object.__setattr__(self, name, modes)
        for name in _FIELDS.values():
            source = getattr(self, name)
            if isinstance(source, str):
                object.__setattr__(self, name, CameraPV(source))
        if callable(self.num_images_counter):
            raise ValueError(
                "num_images_counter is a readback only; pass a PV, or report it "
                "with set_camera_readbacks"
            )

    @classmethod
    def for_area_detector(cls, cam_suffix: str = DEFAULT_CAM_SUFFIX) -> CameraControls:
        """Controls for the areaDetector cam plugin at ``<prefix><cam_suffix>``.

        Uses ``AcquireTime``, ``ImageMode``, ``TriggerMode``, ``NumImages``
        and ``Acquire`` with their ``_RBV`` readbacks, and
        ``NumImagesCounter_RBV``. Combine with :func:`dataclasses.replace`
        to back some controls by callbacks or other PVs instead.

        Parameters
        ----------
        cam_suffix : str, optional
            Suffix of the cam plugin after the viewer's prefix. Default
            ``"cam1:"``.
        """

        def pv(record: str) -> CameraPV:
            return CameraPV(f"{cam_suffix}{record}", f"{cam_suffix}{record}_RBV")

        return cls(
            exposure_time=pv("AcquireTime"),
            image_mode=pv("ImageMode"),
            trigger_mode=pv("TriggerMode"),
            num_images=pv("NumImages"),
            acquire=pv("Acquire"),
            num_images_counter=CameraPV(f"{cam_suffix}NumImagesCounter_RBV"),
        )

    def source(self, key: str) -> CameraSource:
        """The callback, PVs or ``None`` backing a camera control key."""
        source = getattr(self, _FIELDS[key])
        return None if isinstance(source, str) else source

    def pvs(self) -> dict[str, CameraPV]:
        """The PV-backed controls, keyed like the readbacks."""
        return {
            key: source
            for key in _FIELDS
            if isinstance(source := self.source(key), CameraPV)
        }

    def choices(self) -> dict[str, tuple[str, ...]]:
        """Options for each enum control, keyed like the readbacks."""
        return {IMAGE_MODE: self.image_modes, TRIGGER_MODE: self.trigger_modes}


# Readback/setpoint key -> CameraControls field.
_FIELDS = {
    EXPOSURE_TIME: "exposure_time",
    IMAGE_MODE: "image_mode",
    TRIGGER_MODE: "trigger_mode",
    NUM_IMAGES: "num_images",
    ACQUIRING: "acquire",
    NUM_IMAGES_COUNTER: "num_images_counter",
}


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
        # The widget hidden to hide each control: its label+input group, or
        # the Acquire/Stop button itself.
        self._shown_widgets: dict[str, QWidget] = {ACQUIRING: self._acquire_btn}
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
            self._shown_widgets[key] = group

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

    def set_controls_shown(self, shown: Mapping[str, bool]) -> None:
        """Show only the configured controls; hidden ones take no space."""
        for key, is_shown in shown.items():
            self._shown_widgets[key].setHidden(not is_shown)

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
    """Monitors camera readback PVs and writes setpoint PVs."""

    # dict of readback key -> value (None when its PV disconnects)
    readbacks_changed = Signal(object)
    # (key, list of choice names) when the IOC reports an enum's choices
    choices_changed = Signal(str, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._client: _EpicsClient | None = None
        self._subscriptions: list[_Subscription] = []
        self._pvs: dict[str, CameraPV] = {}
        self._choices: dict[str, tuple[str, ...]] = {}

    @property
    def active(self) -> bool:
        return self._client is not None

    @property
    def pvs(self) -> dict[str, CameraPV]:
        """The PVs being followed, keyed like the readbacks."""
        return dict(self._pvs)

    def start(self, pvs: Mapping[str, CameraPV], use_ca: bool = False) -> None:
        """Monitor the readback PVs of ``pvs``."""
        self.stop()
        self._pvs = dict(pvs)
        self._client = _EpicsClient(use_ca)
        for key, pv in self._pvs.items():
            self._subscriptions.append(
                self._client.monitor(
                    pv.readback_pv, functools.partial(self._on_update, key)
                )
            )
        logger.info(
            "Monitoring camera PVs over %s: %s",
            self._client.protocol,
            ", ".join(pv.readback_pv for pv in self._pvs.values()),
        )

    def stop(self) -> None:
        if self._client is None:
            return
        for subscription in self._subscriptions:
            subscription.close()
        self._subscriptions.clear()
        self._client.close()
        self._client = None
        self._pvs = {}
        logger.debug("Stopped monitoring camera PVs")

    def put(self, key: str, value: object) -> None:
        pv = self._pvs.get(key)
        if self._client is None or pv is None or key == NUM_IMAGES_COUNTER:
            return
        choices = self._choices.get(key, ())
        if value in choices:
            # Write enums by index; p4p can only map strings once it has choices.
            value = choices.index(str(value))
        elif key == ACQUIRING:
            value = int(bool(value))
        try:
            # Don't wait: a put to Acquire completes only when acquisition ends.
            self._client.put(pv.setpoint, value)
        except Exception:
            logger.exception("Failed to write %s=%s", pv.setpoint, value)

    def _on_update(self, key: str, value: object) -> None:
        """Called from a worker thread on each readback update."""
        channel = self._pvs[key].readback_pv if key in self._pvs else key
        if is_disconnect(value):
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
                choices = enum_choices(value)
                if choices and choices != self._choices.get(key):
                    self._choices[key] = choices
                    self.choices_changed.emit(key, list(choices))
                index = int(value)  # type: ignore[call-overload]
                readback = choices[index] if 0 <= index < len(choices) else str(value)
        except Exception:
            logger.exception("Unexpected value from %s: %r", channel, value)
            return
        self.readbacks_changed.emit({key: readback})
