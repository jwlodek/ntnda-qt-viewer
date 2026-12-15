"""pyqtgraph-based NTNDArray image viewer widget."""

from __future__ import annotations

import enum
import functools
import logging
import time
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, replace
from typing import SupportsInt, cast

import numpy as np
import pyqtgraph as pg
from pyqtgraph.GraphicsScene import GraphicsScene
from pyqtgraph.GraphicsScene.mouseEvents import MouseClickEvent, MouseDragEvent
from qtpy.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from qtpy.QtGui import QAction, QActionGroup, QCloseEvent, QColor, QPen
from qtpy.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGraphicsGridLayout,
    QGraphicsSceneMouseEvent,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ._camera import (
    ACQUIRING,
    DEFAULT_CAM_SUFFIX,
    EXPOSURE_TIME,
    IMAGE_MODE,
    NUM_IMAGES,
    NUM_IMAGES_COUNTER,
    SETPOINT_KEYS,
    TRIGGER_MODE,
    CameraControls,
    CameraPV,
    _CameraControlsBar,
    _CameraPVs,
)
from ._epics import _EpicsClient
from ._layouts import _FlowLayout
from ._p4p import NTNDAProvider

__all__ = ["DragState", "NTNDAViewerWidget", "ViewerColors"]

logger = logging.getLogger(__name__)

_DEFAULT_MAX_FPS = 30
_DEFAULT_IMAGE_SUFFIX = "Pva1:Image"
_COLORMAPS = ("Grayscale", "JET")
_V_PROFILE_POSITIONS = ("left", "right")
_H_PROFILE_POSITIONS = ("top", "bottom")
_AUTO_SCALE_METHODS = ("percentile", "sigma", "minmax")
# Default clip percentiles, so a few hot pixels don't dominate.
_AUTO_SCALE_PERCENTILES = (0.1, 99.9)
# Default n for robust n-sigma (median +/- n * 1.4826 * MAD).
_AUTO_SCALE_N_SIGMA = 3.0
# Auto levels are estimated from at most this many evenly strided pixels.
_AUTO_SCALE_MAX_SAMPLES = 262_144


def _weak_slot(
    method: Callable[..., object], *args: object, forward: bool = True
) -> Callable[..., None]:
    """A signal slot calling ``method(*args, *signal_args)`` through a weak ref.

    Senders such as actions, buttons and ROIs are children of the viewer, so
    a slot holding the viewer strongly forms a cycle through C++ that Python's
    garbage collector can't see, and the viewer is never freed. With
    ``forward=False`` the signal's own arguments are dropped.
    """
    ref = weakref.WeakMethod(method)  # type: ignore[arg-type]

    def slot(*signal_args: object) -> None:
        bound = ref()
        if bound is not None:
            bound(*args, *(signal_args if forward else ()))

    return slot


_DEFAULT_ROI_COLORS = ("#00ff66", "#ffcc00", "#00d9ff", "#ff3366")
_ROI_PEN_WIDTH = 3
_ROI_HOVER_PEN_WIDTH = 4
# Percentage passed to QColor.lighter() for hovered ROI outlines.
_ROI_HOVER_LIGHTNESS = 140
_PROFILE_LINE_WIDTH = 2
# A profile line for row/column n is drawn at n + 1, the pixel's bottom/right
# edge, so lines on row/column 0 are fully inside the image.
_LINE_OFFSET = 1


@dataclass(frozen=True)
class ViewerColors:
    """Colors of the viewer's plot elements.

    Each color is any name :class:`QColor` accepts, such as ``"#1e1e1e"`` or
    ``"white"``.

    Parameters
    ----------
    background : str, optional
        Background of the image and profile plot area. Default ``"#000000"``.
    axes : str, optional
        Profile plot axis lines, ticks, tick labels and titles. Default
        ``"#969696"``.
    profile_curves : str, optional
        Horizontal and vertical profile curves. Default ``"#00ffff"``.
    profile_lines : str, optional
        Crosshair (profile) lines drawn on the image. Default ``"#ffff00"``.
    roi : sequence of str, optional
        Colors of the first ROIs' outlines and labels, in order. ROIs beyond
        these get generated colors with hues as far as possible from those
        already in use; generation is deterministic, so a given ROI always
        gets the same color. An empty sequence generates every ROI's color.
        Hovered outlines use a lighter shade. Default green, yellow, cyan
        and pink.

    Raises
    ------
    ValueError
        If a color name is invalid.
    """

    background: str = "#000000"
    axes: str = "#969696"
    profile_curves: str = "#00ffff"
    profile_lines: str = "#ffff00"
    roi: tuple[str, ...] = _DEFAULT_ROI_COLORS

    def __post_init__(self) -> None:
        # Accept any sequence (e.g. a list) but store a hashable tuple.
        object.__setattr__(self, "roi", tuple(self.roi))
        named = [
            (f.name, getattr(self, f.name)) for f in fields(self) if f.name != "roi"
        ]
        named += [(f"roi[{i}]", c) for i, c in enumerate(self.roi)]
        for name, value in named:
            if not isinstance(value, str) or not QColor.isValidColorName(value):
                raise ValueError(f"Invalid color for {name}: {value!r}")

    def roi_color(self, idx: int) -> str:
        """Return the color for the ROI at zero-based index ``idx``."""
        if idx < len(self.roi):
            return self.roi[idx]
        return _generated_roi_colors(self.roi, idx - len(self.roi) + 1)[-1]


@functools.cache
def _generated_roi_colors(palette: tuple[str, ...], count: int) -> tuple[str, ...]:
    """Return ``count`` saturated colors with hues distinct from ``palette``.

    Each new hue bisects the widest gap between the hues used so far (ties go
    to the lowest hue), so the sequence depends only on ``palette``.
    """
    hues = sorted({h for c in palette if (h := QColor(c).hsvHueF()) >= 0})
    colors: list[str] = []
    for _ in range(count):
        if hues:
            # Gap from each hue to the next, wrapping; a lone hue spans the circle.
            gaps = [
                ((hues[(i + 1) % len(hues)] - hue) % 1.0 or 1.0, hue)
                for i, hue in enumerate(hues)
            ]
            width, start = max(gaps, key=lambda gap: gap[0])
            hue = (start + width / 2) % 1.0
        else:
            hue = 0.0
        hues = sorted([*hues, hue])
        colors.append(QColor.fromHsvF(hue, 1.0, 1.0).name())
    return tuple(colors)


@dataclass
class _ROIModel:
    suffix: str
    rect: pg.RectROI
    label: pg.TextItem | None = None
    visible: bool = False


class DragState(enum.Enum):
    """Stage of a left-drag on the image, passed to drag hooks."""

    START = "start"
    """The mouse moved with the button held; the drag began."""
    MOVE = "move"
    """The mouse moved further during the drag."""
    FINISH = "finish"
    """The button was released; this is the drag's last call."""


class _ImageViewBox(pg.ViewBox):
    """ViewBox with right-drag zoom-to-rect and double-click reset.

    It reports drags through signals rather than stored callbacks: it is the
    viewer's Qt child, so holding the viewer's bound methods would form a
    cycle through C++ that keeps the viewer alive.
    """

    # x0, x1, y0, y1 of a right-drag rectangle in Set ROI mode.
    roi_rectangle_drawn = Signal(float, float, float, float)
    # DragState, start and current QPointF in view (image) coordinates, for
    # left-drags starting on the image while image drags are enabled.
    image_dragged = Signal(object, object, object)

    def __init__(self) -> None:
        super().__init__()
        self._set_roi_mode = False
        self._drag_image_item: pg.ImageItem | None = None
        self._image_drag_active = False

    def set_roi_drag_mode(self, enabled: bool) -> None:
        self._set_roi_mode = enabled

    def set_image_drag_target(self, image_item: pg.ImageItem | None) -> None:
        """Send left-drags starting on ``image_item`` to :attr:`image_dragged`.

        ``None`` restores panning for every left-drag.
        """
        self._drag_image_item = image_item

    def mouseDoubleClickEvent(self, ev: QGraphicsSceneMouseEvent) -> None:
        self.autoRange(padding=0)
        ev.accept()

    def mouseDragEvent(self, ev: MouseDragEvent, axis: int | None = None) -> None:
        if ev.button() == Qt.MouseButton.RightButton:
            ev.accept()
            if ev.isFinish():
                p1 = self.mapToView(ev.buttonDownPos())
                p2 = self.mapToView(ev.pos())
                x0, x1 = sorted([p1.x(), p2.x()])
                y0, y1 = sorted([p1.y(), p2.y()])
                if self._set_roi_mode:
                    self.roi_rectangle_drawn.emit(x0, x1, y0, y1)
                else:
                    self.setRange(xRange=(x0, x1), yRange=(y0, y1), padding=0)
                self.rbScaleBox.hide()
            else:
                self.updateScaleBox(ev.buttonDownPos(), ev.pos())
        elif ev.button() == Qt.MouseButton.LeftButton and self._handle_image_drag(ev):
            ev.accept()
        else:
            super().mouseDragEvent(ev, axis)

    def _handle_image_drag(self, ev: MouseDragEvent) -> bool:
        """Emit :attr:`image_dragged` for a left-drag; False lets it pan."""
        image_item = self._drag_image_item
        start = self.mapToView(ev.buttonDownPos())
        if ev.isStart():
            # Take the drag only if it starts on the image (pixel bounds in
            # view coordinates; empty before the first frame).
            bounds = (
                None
                if image_item is None
                else image_item.mapRectToView(image_item.boundingRect())
            )
            self._image_drag_active = bounds is not None and bounds.contains(start)
            state = DragState.START
        elif ev.isFinish():
            state = DragState.FINISH
        else:
            state = DragState.MOVE
        if not self._image_drag_active:
            return False
        if state is DragState.FINISH:
            self._image_drag_active = False
        self.image_dragged.emit(state, start, self.mapToView(ev.pos()))
        return True


class _RotatedTickAxisItem(pg.AxisItem):
    """Top/bottom axis with tick labels rotated 90 degrees to avoid overlap."""

    def __init__(self, orientation: str, **kwargs: object) -> None:
        if orientation not in ("top", "bottom"):
            raise ValueError(
                f"orientation must be 'top' or 'bottom', got {orientation!r}"
            )
        self._suppress_text_size = False
        super().__init__(orientation, **kwargs)  # type: ignore[arg-type]

    def _updateMaxTextSize(self, x: int) -> None:  # noqa: N802
        if not self._suppress_text_size:
            super()._updateMaxTextSize(x)

    def generateDrawSpecs(self, p):  # type: ignore[no-untyped-def]  # noqa: N802
        # Base class sizes the axis by label height; rotated labels need width.
        self._suppress_text_size = True
        try:
            axis_spec, tick_specs, text_specs = super().generateDrawSpecs(p)
        finally:
            self._suppress_text_size = False
        rotated = []
        max_width = 0.0
        for rect, _flags, text in text_specs:
            anchor = rect.bottom() if self.orientation == "top" else rect.top()
            rotated.append(
                (rect.center().x(), anchor, rect.width(), rect.height(), text)
            )
            max_width = max(max_width, rect.width())
        self._updateMaxTextSize(int(np.ceil(max_width)))
        return axis_spec, tick_specs, rotated

    def drawPicture(self, p, axisSpec, tickSpecs, textSpecs):  # type: ignore[no-untyped-def]  # noqa: N802, N803
        super().drawPicture(p, axisSpec, tickSpecs, [])
        # After rotating 90 degrees, local +x points down on screen.
        if self.orientation == "bottom":
            align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        else:
            align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        flags = int(align | Qt.TextFlag.TextDontClip)
        for x, anchor, width, height, text in textSpecs:
            p.save()
            p.translate(x, anchor)
            p.rotate(90)
            left = 0.0 if self.orientation == "bottom" else -width
            p.drawText(QRectF(left, -height / 2, width, height), flags, text)
            p.restore()


class _StatusIndicator(QLabel):
    """A small coloured circle that indicates connection status."""

    _DIAMETER = 14

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(self._DIAMETER, self._DIAMETER)
        self.set_connected(False)

    def set_connected(self, connected: bool) -> None:
        colour = QColor("#22c55e") if connected else QColor("#ef4444")
        self.setStyleSheet(
            f"background-color: {colour.name()};border-radius: {self._DIAMETER // 2}px;"
        )


class NTNDAViewerWidget(QWidget):
    """Live image viewer for EPICS NTNDArray (or flat waveform) PVs.

    Shows the image with draggable crosshair lines, linked horizontal and
    vertical pixel profile plots, ROI overlays backed by areaDetector ROI
    plugin PVs, and a settings menu for scaling, colormap and layout.

    Parameters
    ----------
    prefix : str
        Top-level PV prefix, e.g. ``"DEV:XSPD1:"``. With ``raw_waveform=True``
        this is the full array PV name. ROI PVs are always
        ``<prefix><roi suffix>{MinX,MinY,SizeX,SizeY}``.
    image_suffix : str, optional
        Suffix of the NTNDArray image PV, which is ``<prefix><image_suffix>``.
        Ignored when ``raw_waveform=True``. Default ``"Pva1:Image"``.
    auto_resize_on_first_image : bool, optional
        Resize the widget to fit the first received frame. Useful for
        stand-alone windows, usually off when embedded. Default ``False``.
    parent : QWidget or None, optional
        Qt parent widget.
    colormap : {"Grayscale", "JET"} or None, optional
        Initial colormap for mono images. ``None`` means Grayscale. Ignored
        (with a logged warning if set) for color images.
    show_profile_lines : bool, optional
        Show the crosshair lines on the image. Default ``False``.
    show_roi_controls : bool, optional
        Show the ROI controls bar under the image. Default ``True``.
    v_profile_position : {"left", "right"}, optional
        Side of the image for the vertical profile plot. Default ``"left"``.
    h_profile_position : {"top", "bottom"}, optional
        Side of the image for the horizontal profile plot. Default
        ``"bottom"``.
    preserve_aspect_ratio : bool, optional
        Keep square image pixels on resize, filling leftover space with the
        background color. The profile plots stay attached to the image edges.
        Default ``False``.
    colors : ViewerColors or None, optional
        Colors of the background, profile plots, profile lines and ROIs.
        ``None`` uses the :class:`ViewerColors` defaults. Can be changed later
        with :meth:`set_colors` or from the Settings menu.
    use_opengl : bool, optional
        Render the plots with an OpenGL viewport. On some Linux setups this
        stops popup menus from painting. Default ``False``.
    raw_waveform : bool, optional
        Treat the PV as a flat array instead of an NTNDArray. Requires
        ``image_shape``. Default ``False``.
    image_shape : tuple of int or None, optional
        ``(rows, cols)`` used to reshape the flat array. Only valid with
        ``raw_waveform=True``.
    color : bool, optional
        The flat array is interleaved RGB. Only valid with
        ``raw_waveform=True``. Default ``False``.
    use_ca : bool, optional
        Use Channel Access instead of PVAccess for every PV: the image, the
        ROI PVs and the camera control PVs. Only valid with
        ``raw_waveform=True``, since NTNDArrays are PVAccess only. Default
        ``False``.
    num_rois : int, optional
        Number of ROIs. Default ``4``.
    roi_suffix_pattern : str, optional
        Format string producing ROI suffixes for ``1..num_rois``. Default
        ``"ROI{}:"``.
    scale_min, scale_max : float or None, optional
        Start in manual scaling over this range. Must be passed together.
    log_scale : bool, optional
        Start with log intensity scaling. Default ``False``.
    auto_scale_method : {"percentile", "sigma", "minmax"}, optional
        How levels are chosen in auto scaling. Default ``"percentile"``.
    auto_scale_percentiles : tuple of float, optional
        Low and high clip percentiles for ``"percentile"``. Default
        ``(0.1, 99.9)``.
    auto_scale_n_sigma : float, optional
        N for ``"sigma"``: median +/- N robust standard deviations.
        Default ``3.0``.
    push_frame : callable or None, optional
        Registration function called once with :meth:`push_frame`, e.g.
        ``camera.subscribe``. When given (callback mode) the viewer never
        talks to CA/PVA: frames come only from the hook, ROIs are kept in
        memory, and the connection indicator shows whether the viewer is
        connected. Default ``None`` reads frames and ROIs from PVs.
    show_camera_controls : bool, optional
        Show the camera controls bar (exposure time, image mode, trigger
        mode, number of images and an Acquire/Stop toggle) under the top
        row; the acquire state and images acquired appear in the status
        bar. Controls not configured in ``camera_controls`` are hidden.
        Default ``False``.
    cam_suffix : str, optional
        areaDetector cam plugin suffix used when ``camera_controls`` is
        ``None``: the controls then use
        ``CameraControls.for_area_detector(cam_suffix)``, i.e. the
        ``<prefix><cam_suffix>`` ``AcquireTime``, ``ImageMode``,
        ``TriggerMode``, ``NumImages`` and ``Acquire`` PVs with their
        ``_RBV`` readbacks and ``NumImagesCounter_RBV``. Default ``"cam1:"``.
    camera_controls : CameraControls or None, optional
        What backs each camera control: setpoint callbacks, PVs or nothing,
        mixed freely and independent of ``push_frame``. PV names are
        suffixes appended to the prefix, and are followed while the viewer
        is connected; callback-backed controls report
        readbacks with :meth:`set_camera_readbacks`. Default ``None`` uses
        the areaDetector cam PVs (see ``cam_suffix``).

    Raises
    ------
    ValueError
        If an option is out of range or options are combined invalidly.

    Notes
    -----
    Frames can also be fed in-process, without CA or PVA, by registering
    :meth:`push_frame` as a callback with any data producer. Pushed frames
    are only shown while the viewer is connected. Likewise, the camera
    controls can drive any camera through callbacks in ``camera_controls``
    and :meth:`set_camera_readbacks`.
    """

    _pushed_frame = Signal(object)
    _camera_readbacks = Signal(object)

    def __init__(
        self,
        prefix: str,
        image_suffix: str = _DEFAULT_IMAGE_SUFFIX,
        auto_resize_on_first_image: bool = False,
        parent: QWidget | None = None,
        *,
        colormap: str | None = None,
        show_profile_lines: bool = False,
        show_roi_controls: bool = True,
        v_profile_position: str = "left",
        h_profile_position: str = "bottom",
        preserve_aspect_ratio: bool = False,
        colors: ViewerColors | None = None,
        use_opengl: bool = False,
        raw_waveform: bool = False,
        image_shape: tuple[int, int] | None = None,
        color: bool = False,
        use_ca: bool = False,
        num_rois: int = 4,
        roi_suffix_pattern: str = "ROI{}:",
        scale_min: float | None = None,
        scale_max: float | None = None,
        log_scale: bool = False,
        auto_scale_method: str = _AUTO_SCALE_METHODS[0],
        auto_scale_percentiles: tuple[float, float] = _AUTO_SCALE_PERCENTILES,
        auto_scale_n_sigma: float = _AUTO_SCALE_N_SIGMA,
        push_frame: Callable[[Callable[[np.ndarray], None]], object] | None = None,
        show_camera_controls: bool = False,
        cam_suffix: str = DEFAULT_CAM_SUFFIX,
        camera_controls: CameraControls | None = None,
    ) -> None:
        if colormap is not None and colormap not in _COLORMAPS:
            raise ValueError(f"colormap must be one of {_COLORMAPS}, got {colormap!r}")
        if auto_scale_method not in _AUTO_SCALE_METHODS:
            raise ValueError(
                f"auto_scale_method must be one of {_AUTO_SCALE_METHODS}, "
                f"got {auto_scale_method!r}"
            )
        low_pct, high_pct = (float(p) for p in auto_scale_percentiles)
        if not 0.0 <= low_pct < high_pct <= 100.0:
            raise ValueError(
                "auto_scale_percentiles must satisfy 0 <= low < high <= 100, "
                f"got {auto_scale_percentiles!r}"
            )
        auto_scale_n_sigma = float(auto_scale_n_sigma)
        if auto_scale_n_sigma <= 0.0:
            raise ValueError(
                f"auto_scale_n_sigma must be > 0, got {auto_scale_n_sigma}"
            )
        if (scale_min is None) != (scale_max is None):
            raise ValueError("scale_min and scale_max must be passed together")
        if scale_min is not None and scale_max is not None:
            scale_min, scale_max = float(scale_min), float(scale_max)
            if scale_min >= scale_max:
                raise ValueError(
                    f"scale_min {scale_min} must be less than scale_max {scale_max}"
                )
        if v_profile_position not in _V_PROFILE_POSITIONS:
            raise ValueError(
                f"v_profile_position must be one of {_V_PROFILE_POSITIONS}, "
                f"got {v_profile_position!r}"
            )
        if h_profile_position not in _H_PROFILE_POSITIONS:
            raise ValueError(
                f"h_profile_position must be one of {_H_PROFILE_POSITIONS}, "
                f"got {h_profile_position!r}"
            )
        if not raw_waveform:
            if image_shape is not None or color or use_ca:
                raise ValueError(
                    "image_shape, color and use_ca only apply when raw_waveform=True"
                )
        else:
            if (
                image_shape is None
                or len(image_shape) != 2
                or any(int(n) <= 0 for n in image_shape)
            ):
                raise ValueError(
                    "image_shape (rows, cols) of positive ints is required when "
                    f"raw_waveform=True, got {image_shape!r}"
                )
            image_shape = (int(image_shape[0]), int(image_shape[1]))
        if num_rois < 0:
            raise ValueError(f"num_rois must be >= 0, got {num_rois}")
        roi_suffixes = [roi_suffix_pattern.format(i) for i in range(1, num_rois + 1)]

        super().__init__(parent)
        self.setWindowTitle("ntnda-qt-viewer")

        self._prefix = prefix
        self._image_suffix = image_suffix
        # Raw waveform mode: prefix is the full array PV; ROIs remain <prefix><roi>.
        self._raw_waveform = raw_waveform
        self._use_pv = push_frame is None
        self._running = False
        self._roi_suffixes = roi_suffixes
        self._auto_resize_on_first_image = auto_resize_on_first_image
        self._provider = NTNDAProvider(
            self._build_image_channel(),
            raw_waveform=raw_waveform,
            image_shape=image_shape,
            color=color,
            use_ca=use_ca,
        )
        self._current_image: np.ndarray | None = None
        self._pending_image: np.ndarray | None = None
        self._connected = False
        self._updating_crosshair = False
        self._use_ca = use_ca
        self._roi_client: _EpicsClient | None = None
        self._roi_models: list[_ROIModel] = []
        self._roi_enable_checks: list[QCheckBox] = []
        self._roi_set_buttons: list[QPushButton] = []
        self._active_roi_idx = 0
        self._set_roi_mode = False
        self._selected_colormap = colormap or "Grayscale"
        self._current_colormap = self._selected_colormap
        # Colormaps don't apply to color images; warn once if one was requested.
        self._colormap_requested = colormap is not None
        self._warned_colormap_ignored = False
        self._show_profile_lines = show_profile_lines
        self._show_roi_controls = show_roi_controls
        self._use_opengl = use_opengl
        self._v_profile_position = v_profile_position
        self._h_profile_position = h_profile_position
        self._preserve_aspect_ratio = preserve_aspect_ratio
        self._colors = colors if colors is not None else ViewerColors()
        self._fitting_aspect_ratio = False
        self._aspect_pad = (0.0, 0.0)
        self._show_roi_labels = False
        self._jet_lut = self._build_jet_lut()
        self._scale_mode = "auto" if scale_min is None else "manual"
        self._manual_scaling_enabled = False
        self._log_scale = log_scale
        self._auto_method = auto_scale_method
        self._auto_percentiles = (low_pct, high_pct)
        self._auto_n_sigma = auto_scale_n_sigma
        self._manual_min: float | None = scale_min
        self._manual_max: float | None = scale_max
        # Keep init-provided limits instead of resetting them to the dtype range.
        self._manual_range_from_init = scale_min is not None or scale_max is not None
        self._max_fps = _DEFAULT_MAX_FPS
        self._data_dtype: np.dtype | None = None
        self._fps_last_time = time.monotonic()
        self._fps_frame_count = 0
        self._fps = 0.0

        self._cross_row = 0
        self._cross_col = 0
        self._hover_pos: str = ""
        self._hover_x: int = -1
        self._hover_y: int = -1
        self._roi_set_mode_active = self._set_roi_mode
        self._click_hooks: list[Callable[[int, int], object]] = []
        self._drag_hooks: list[Callable[[DragState, int, int, int, int], object]] = []
        self._show_camera_controls = show_camera_controls
        self._cam_suffix = cam_suffix
        self._camera_controls_spec = camera_controls
        self._camera_pvs = _CameraPVs(self)
        # Last reported acquire state and image counter; None until reported.
        self._camera_acquiring: bool | None = None
        self._camera_image_count: int | None = None

        self._init_ui()
        self._connect_signals()

        self._display_timer = QTimer(self)
        self._display_timer.setInterval(max(1, int(round(1000.0 / self._max_fps))))
        self._display_timer.timeout.connect(self._refresh_display)

        if push_frame is not None:
            push_frame(self.push_frame)
        logger.debug(
            "Created viewer (prefix=%r, image_suffix=%r, rois=%s, raw_waveform=%s, "
            "use_pv=%s)",
            self._prefix,
            self._image_suffix,
            self._roi_suffixes,
            self._raw_waveform,
            self._use_pv,
        )

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)

        # --- controls bar ---
        controls = QHBoxLayout()
        controls.setContentsMargins(4, 2, 4, 2)

        self._indicator = _StatusIndicator()
        controls.addWidget(self._indicator)

        controls.addWidget(QLabel("PV:" if self._raw_waveform else "Prefix:"))
        self._prefix_edit = QLineEdit(self._prefix)
        controls.addWidget(self._prefix_edit)

        # Keep these widgets as state holders for existing signal flow.
        self._colormap_combo = QComboBox()
        self._colormap_combo.addItems(list(_COLORMAPS))
        self._colormap_combo.setCurrentText(self._selected_colormap)

        self._show_profile_lines_check = QCheckBox("Show Profile Lines")
        self._show_profile_lines_check.setChecked(self._show_profile_lines)

        self._settings_btn = QPushButton("Settings")
        controls.addWidget(self._settings_btn)
        self._build_settings_menu()

        self._connect_btn = QPushButton("Connect")
        self._disconnect_btn = QPushButton("Disconnect")
        self._disconnect_btn.setEnabled(False)
        controls.addWidget(self._connect_btn)
        controls.addWidget(self._disconnect_btn)
        root.addLayout(controls)

        # --- camera controls bar ---
        # PV-backed enums replace these with the IOC's choices once connected.
        self._camera_bar = _CameraControlsBar(self.camera_controls.choices(), self)
        root.addWidget(self._camera_bar)
        self._camera_bar.setVisible(self._show_camera_controls)

        # --- graphics layout: aligned image + profile plots ---
        self._glw = pg.GraphicsLayoutWidget()
        self._glw.setBackground(self._colors.background)
        # Off by default: a QOpenGLWidget viewport can stop popup menus from painting.
        if self._use_opengl:
            self._glw.useOpenGL(True)
        if isinstance(self._glw, QWidget):
            root.addWidget(self._glw, stretch=1)

        # --- ROI controls bar ---
        self._roi_controls_widget = QWidget(self)
        self._roi_controls_layout = _FlowLayout(
            self._roi_controls_widget, margin=0, hspacing=6, vspacing=4
        )
        self._rebuild_roi_controls()
        root.addWidget(self._roi_controls_widget)
        self._roi_controls_widget.setVisible(self._show_roi_controls)

        # Vertical profile plot; placed in the layout by _apply_profile_layout()
        self._v_profile_plot = pg.PlotItem()
        self._v_profile_plot.getViewBox().setMouseEnabled(x=False, y=False)
        self._v_profile_plot.setMenuEnabled(False)
        for side in ("left", "bottom"):
            self._v_profile_plot.hideAxis(side)
        self._v_profile_plot.getViewBox().invertY(True)
        self._v_profile_curve: pg.PlotDataItem = self._v_profile_plot.plot(
            pen=self._colors.profile_curves
        )

        # Image plot; placed in the layout by _apply_profile_layout()
        self._image_vb = _ImageViewBox()
        self._image_plot = pg.PlotItem(viewBox=self._image_vb)
        self._image_vb.setMouseEnabled(x=True, y=True)
        self._image_plot.setMenuEnabled(False)
        self._image_plot.hideAxis("left")
        self._image_plot.hideAxis("bottom")
        # Image convention (as in ImageJ): row 0 at the top, column 0 at the left.
        self._image_vb.invertY(True)
        self._image_vb.set_roi_drag_mode(False)
        self._image_item = pg.ImageItem(autoDownsample=True, axisOrder="row-major")
        self._image_plot.addItem(self._image_item)

        self._create_roi_overlays()

        # Mouse hover tracking
        scene = cast(GraphicsScene, self._glw.scene())
        self._proxy = pg.SignalProxy(
            scene.sigMouseMoved,
            rateLimit=30,
            slot=self._on_mouse_moved,
        )
        scene.sigMouseClicked.connect(self._on_mouse_clicked)

        # Link vertical profile Y axis to image Y axis
        self._v_profile_plot.getViewBox().setYLink(self._image_vb)

        # Crosshair lines on the image
        self._h_image_line = pg.InfiniteLine(
            pos=0, angle=0, movable=True, pen=self._profile_line_pen()
        )
        self._v_image_line = pg.InfiniteLine(
            pos=0, angle=90, movable=True, pen=self._profile_line_pen()
        )
        # Keep crosshairs above ROI overlays, which may be re-created later.
        for line in (self._h_image_line, self._v_image_line):
            line.setZValue(100)
            # Shown once the first image arrives.
            line.setVisible(False)
            self._image_plot.addItem(line)

        # Horizontal profile plot; placed in the layout by _apply_profile_layout()
        self._h_profile_plot = pg.PlotItem()
        self._h_profile_plot.getViewBox().setMouseEnabled(x=False, y=False)
        self._h_profile_plot.setMenuEnabled(False)
        for side in ("left", "bottom"):
            self._h_profile_plot.hideAxis(side)
        self._h_profile_curve: pg.PlotDataItem = self._h_profile_plot.plot(
            pen=self._colors.profile_curves
        )

        # Link horizontal profile X axis to image X axis
        self._h_profile_plot.getViewBox().setXLink(self._image_vb)

        self._profile_axes: list[pg.AxisItem] = []
        self._apply_profile_layout()

        grid = cast(QGraphicsGridLayout, self._glw.ci.layout)
        # Qt returns the out-parameters as a tuple, but the stub says None.
        margins: tuple[float, float, float, float] = grid.getContentsMargins()  # type: ignore
        self._base_layout_margins = margins
        # No setAspectLocked: its limit clamping shrinks the range on resize.
        self._image_vb.sigResized.connect(self._fit_aspect_ratio)
        self._image_vb.sigRangeChanged.connect(self._fit_aspect_ratio)
        self._image_vb.roi_rectangle_drawn.connect(self._on_set_roi_rectangle)
        self._image_vb.image_dragged.connect(self._on_image_drag)

        # --- status bar ---
        self._status_label = QLabel("Idle")
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self._status_label)

    # ------------------------------------------------------------------
    # Signal wiring
    # ------------------------------------------------------------------

    def _connect_signals(self) -> None:
        self._connect_btn.clicked.connect(self.connect_stream)
        self._disconnect_btn.clicked.connect(self.disconnect_stream)
        self._provider.new_frame.connect(self._on_new_frame)
        self._provider.disconnected.connect(self._on_disconnected)
        self._provider.no_image.connect(self._on_no_image)
        self._pushed_frame.connect(self._on_pushed_frame)
        self._camera_bar.setpoint_requested.connect(self._on_camera_setpoint)
        self._camera_readbacks.connect(self._on_camera_readbacks)
        self._camera_pvs.readbacks_changed.connect(self._on_camera_readbacks)
        self._camera_pvs.choices_changed.connect(self._camera_bar.set_choices)
        self._refresh_camera_controls()
        self._colormap_combo.currentTextChanged.connect(self._on_colormap_changed)
        self._show_profile_lines_check.toggled.connect(self._on_profile_lines_toggled)

        # Draggable crosshair lines on the image
        self._h_image_line.sigPositionChanged.connect(self._on_image_h_line_moved)
        self._v_image_line.sigPositionChanged.connect(self._on_image_v_line_moved)

    def _build_settings_menu(self) -> None:
        menu = QMenu(self)

        scaling_action = menu.addAction("Scaling...")
        scaling_action.triggered.connect(self._open_scaling_dialog)

        self._image_suffix_action = menu.addAction("")
        self._image_suffix_action.triggered.connect(self._open_image_suffix_dialog)
        self._refresh_image_suffix_action_text()
        self._image_suffix_action.setVisible(self._use_pv and not self._raw_waveform)

        self._max_framerate_action = menu.addAction("")
        self._max_framerate_action.triggered.connect(self._open_max_framerate_dialog)
        self._refresh_max_framerate_action_text()

        menu.addSeparator()
        self._roi_management_action = menu.addAction("ROI Management...")
        self._roi_management_action.triggered.connect(self._open_roi_management_dialog)

        self._show_profile_lines_action = menu.addAction("Show Profile Lines")
        self._show_profile_lines_action.setCheckable(True)
        self._show_profile_lines_action.setChecked(self._show_profile_lines)
        self._show_profile_lines_action.toggled.connect(
            self._show_profile_lines_check.setChecked
        )

        self._show_roi_labels_action = menu.addAction("Show ROI Labels")
        self._show_roi_labels_action.setCheckable(True)
        self._show_roi_labels_action.setChecked(self._show_roi_labels)
        self._show_roi_labels_action.toggled.connect(self._on_show_roi_labels_toggled)

        self._show_roi_controls_action = menu.addAction("Show ROI Controls")
        self._show_roi_controls_action.setCheckable(True)
        self._show_roi_controls_action.setChecked(self._show_roi_controls)
        self._show_roi_controls_action.toggled.connect(
            self._on_show_roi_controls_toggled
        )

        self._show_camera_controls_action = menu.addAction("Show Camera Controls")
        self._show_camera_controls_action.setCheckable(True)
        self._show_camera_controls_action.setChecked(self._show_camera_controls)
        self._show_camera_controls_action.toggled.connect(
            self.set_camera_controls_visible
        )

        self._preserve_aspect_ratio_action = menu.addAction("Preserve Aspect Ratio")
        self._preserve_aspect_ratio_action.setCheckable(True)
        self._preserve_aspect_ratio_action.setChecked(self._preserve_aspect_ratio)
        self._preserve_aspect_ratio_action.toggled.connect(
            self._set_preserve_aspect_ratio
        )

        v_pos_menu = menu.addMenu("Vertical Profile Position")
        self._v_profile_position_actions: dict[str, QAction] = {}
        v_pos_group = QActionGroup(self)
        v_pos_group.setExclusive(True)
        for pos in _V_PROFILE_POSITIONS:
            action = v_pos_menu.addAction(pos.capitalize())
            action.setCheckable(True)
            action.setChecked(pos == self._v_profile_position)
            v_pos_group.addAction(action)

            action.triggered.connect(
                _weak_slot(self._set_v_profile_position, pos, forward=False)
            )
            self._v_profile_position_actions[pos] = action

        h_pos_menu = menu.addMenu("Horizontal Profile Position")
        self._h_profile_position_actions: dict[str, QAction] = {}
        h_pos_group = QActionGroup(self)
        h_pos_group.setExclusive(True)
        for pos in _H_PROFILE_POSITIONS:
            action = h_pos_menu.addAction(pos.capitalize())
            action.setCheckable(True)
            action.setChecked(pos == self._h_profile_position)
            h_pos_group.addAction(action)

            action.triggered.connect(
                _weak_slot(self._set_h_profile_position, pos, forward=False)
            )
            self._h_profile_position_actions[pos] = action

        menu.addSeparator()
        colormap_menu = menu.addMenu("Colormap")
        self._colormap_actions: dict[str, QAction] = {}
        action_group = QActionGroup(self)
        action_group.setExclusive(True)
        for name in _COLORMAPS:
            action = colormap_menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name == self._selected_colormap)
            action_group.addAction(action)

            action.triggered.connect(
                _weak_slot(self._select_colormap, name, forward=False)
            )
            self._colormap_actions[name] = action

        colors_action = menu.addAction("Colors...")
        colors_action.triggered.connect(self._open_colors_dialog)

        self._settings_btn.setMenu(menu)

    def _on_show_roi_controls_toggled(self, visible: bool) -> None:
        self._show_roi_controls = visible
        self._roi_controls_widget.setVisible(visible)

    def _set_preserve_aspect_ratio(self, enabled: bool) -> None:
        logger.debug("Preserve aspect ratio set to %s", enabled)
        self._preserve_aspect_ratio = enabled
        self._fit_aspect_ratio()
        self._reset_image_range()

    def _reset_image_range(self) -> None:
        if self._current_image is None:
            return
        rows, cols = self._current_image.shape[:2]
        self._image_vb.setRange(xRange=(0, cols), yRange=(0, rows), padding=0)

    def _fit_aspect_ratio(self, *_: object) -> None:
        """Pad the plot grid so the image cell matches the view range aspect."""
        if self._fitting_aspect_ratio:
            return
        grid = cast(QGraphicsGridLayout, self._glw.ci.layout)
        left, top, right, bottom = self._base_layout_margins
        (x_min, x_max), (y_min, y_max) = self._image_vb.viewRange()
        x_span, y_span = x_max - x_min, y_max - y_min
        if (
            not self._preserve_aspect_ratio
            or self._current_image is None
            or x_span <= 0
            or y_span <= 0
        ):
            if self._aspect_pad != (0.0, 0.0):
                self._aspect_pad = (0.0, 0.0)
                grid.setContentsMargins(left, top, right, bottom)
            return
        aspect = x_span / y_span
        pad_x, pad_y = self._aspect_pad
        self._fitting_aspect_ratio = True
        try:
            # Profile cells share the slack, so padding converges over a few passes.
            for _attempt in range(10):
                w, h = self._image_vb.width(), self._image_vb.height()
                if w <= 0 or h <= 0:
                    # Padding outgrew a shrunken widget; start over from none.
                    if pad_x == pad_y == 0.0:
                        break
                    pad_x = pad_y = 0.0
                elif w - h * aspect > 0.5:
                    if pad_y > 0:
                        pad_y = max(0.0, pad_y - (w / aspect - h))
                    else:
                        pad_x += w - h * aspect
                elif h - w / aspect > 0.5:
                    if pad_x > 0:
                        pad_x = max(0.0, pad_x - (h * aspect - w))
                    else:
                        pad_y += h - w / aspect
                else:
                    break
                grid.setContentsMargins(
                    left + pad_x / 2,
                    top + pad_y / 2,
                    right + pad_x / 2,
                    bottom + pad_y / 2,
                )
                grid.activate()
        finally:
            self._aspect_pad = (pad_x, pad_y)
            self._fitting_aspect_ratio = False

    def _set_v_profile_position(self, position: str) -> None:
        if position not in _V_PROFILE_POSITIONS:
            raise ValueError(f"Invalid vertical profile position: {position!r}")
        self._v_profile_position = position
        logger.debug("Vertical profile position set to %s", position)
        self._v_profile_position_actions[position].setChecked(True)
        self._apply_profile_layout()
        self._fit_aspect_ratio()

    def _set_h_profile_position(self, position: str) -> None:
        if position not in _H_PROFILE_POSITIONS:
            raise ValueError(f"Invalid horizontal profile position: {position!r}")
        self._h_profile_position = position
        logger.debug("Horizontal profile position set to %s", position)
        self._h_profile_position_actions[position].setChecked(True)
        self._apply_profile_layout()
        self._fit_aspect_ratio()

    def _apply_profile_layout(self) -> None:
        ci = self._glw.ci
        for item in (self._image_plot, self._v_profile_plot, self._h_profile_plot):
            if item in ci.items:
                ci.removeItem(item)
        for axis in self._profile_axes:
            ci.removeItem(axis)
            axis.unlinkFromView()

        # 4x3 grid. Axes sit in their own cells (not inside the PlotItems) so
        # profile view boxes stay pixel-aligned with the image and with each
        # other's axes. Columns/rows are ordered outer-to-inner per side.
        v_left = self._v_profile_position == "left"
        h_bottom = self._h_profile_position == "bottom"
        v_pix_col, v_col, img_col, h_int_col = (0, 1, 2, 3) if v_left else (3, 2, 1, 0)
        img_row, h_row, h_pix_row = (0, 1, 2) if h_bottom else (2, 1, 0)

        ci.addItem(self._image_plot, row=img_row, col=img_col)
        ci.addItem(self._v_profile_plot, row=img_row, col=v_col)
        ci.addItem(self._h_profile_plot, row=h_row, col=img_col)

        v_vb = self._v_profile_plot.getViewBox()
        h_vb = self._h_profile_plot.getViewBox()
        v_pix_axis = pg.AxisItem("left" if v_left else "right")
        h_pix_axis = pg.AxisItem("bottom" if h_bottom else "top")
        h_int_axis = pg.AxisItem("right" if v_left else "left", text="Intensity")
        v_int_axis = _RotatedTickAxisItem(
            "bottom" if h_bottom else "top", text="Intensity"
        )
        # The V intensity axis shares the corner cell beside the H profile.
        placements = (
            (v_pix_axis, v_vb, img_row, v_pix_col),
            (h_pix_axis, h_vb, h_pix_row, img_col),
            (h_int_axis, h_vb, h_row, h_int_col),
            (v_int_axis, v_vb, h_row, v_col),
        )
        for axis, vb, row, col in placements:
            axis.linkToView(vb)
            self._style_axis(axis)
            ci.addItem(axis, row=row, col=col)
        self._profile_axes = [v_pix_axis, h_pix_axis, h_int_axis, v_int_axis]
        self._h_intensity_axis = h_int_axis
        self._v_intensity_axis = v_int_axis

        # Image row/col gets most space; axis rows/cols size to their contents.
        # GraphicsLayout shadows QGraphicsWidget.layout() with its grid layout.
        layout = cast(QGraphicsGridLayout, ci.layout)
        layout.setAlignment(
            v_int_axis,
            Qt.AlignmentFlag.AlignTop if h_bottom else Qt.AlignmentFlag.AlignBottom,
        )
        layout = cast(QGraphicsGridLayout, ci.layout)
        for i in range(4):
            layout.setRowStretchFactor(i, 0)
            layout.setColumnStretchFactor(i, 0)
        layout.setRowStretchFactor(img_row, 5)
        layout.setRowStretchFactor(h_row, 1)
        layout.setColumnStretchFactor(img_col, 5)
        layout.setColumnStretchFactor(v_col, 1)

    def _refresh_image_suffix_action_text(self) -> None:
        self._image_suffix_action.setText(f"Image Suffix... ({self._image_suffix})")

    def _open_image_suffix_dialog(self) -> None:
        suffix, accepted = QInputDialog.getText(
            self,
            "Image Suffix",
            "Image PV suffix, used as <prefix><suffix>",
            text=self._image_suffix,
        )
        if not accepted:
            return
        suffix = suffix.strip()
        if not suffix:
            QMessageBox.warning(self, "Image Suffix", "Image suffix cannot be empty.")
            return
        self._image_suffix = suffix
        logger.info("Image suffix set to %r", suffix)
        self._refresh_image_suffix_action_text()

    def _set_image_suffix_action_enabled(self, enabled: bool) -> None:
        self._image_suffix_action.setEnabled(enabled)

    def _on_show_roi_labels_toggled(self, enabled: bool) -> None:
        self._show_roi_labels = enabled
        self._update_roi_label_visibility()

    def _update_roi_label_visibility(self) -> None:
        for model in self._roi_models:
            if model.label is not None:
                model.label.setVisible(self._show_roi_labels and model.visible)

    def _open_roi_management_dialog(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("ROI Management")
        dialog.setMinimumWidth(400)
        dialog.setMinimumHeight(300)
        layout = QVBoxLayout(dialog)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout(scroll_widget)
        scroll_layout.setSpacing(8)

        suffix_edits: dict[int, QLineEdit] = {}

        def populate_roi_widgets() -> None:
            while scroll_layout.count() > 0:
                item = scroll_layout.takeAt(0)
                if item and item.widget():
                    widget = item.widget()
                    if widget:
                        widget.deleteLater()
            suffix_edits.clear()

            for idx, suffix in enumerate(self._roi_suffixes):
                group = QWidget()
                group_layout = QHBoxLayout(group)
                group_layout.setContentsMargins(6, 4, 6, 4)
                group_layout.setSpacing(6)

                label = QLabel(f"ROI{idx + 1}:")
                label.setMinimumWidth(50)
                group_layout.addWidget(label)

                suffix_label = QLabel("Suffix:")
                group_layout.addWidget(suffix_label)

                suffix_edit = QLineEdit(suffix)
                suffix_edit.setMinimumWidth(100)
                group_layout.addWidget(suffix_edit)

                remove_btn = QPushButton("✕")
                remove_btn.setMaximumWidth(40)

                def make_remove_handler(roi_idx: int) -> Callable[[], None]:
                    def remove_roi() -> None:
                        if len(self._roi_suffixes) <= 1:
                            QMessageBox.warning(
                                dialog, "ROIs", "At least one ROI must remain."
                            )
                            return
                        self._roi_suffixes.pop(roi_idx)
                        self._rebuild_roi_configuration()
                        populate_roi_widgets()

                    return remove_roi

                remove_btn.clicked.connect(make_remove_handler(idx))
                group_layout.addWidget(remove_btn)

                scroll_layout.addWidget(group)
                suffix_edits[idx] = suffix_edit

            scroll_layout.addStretch()

        populate_roi_widgets()
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)

        button_layout = QHBoxLayout()
        add_btn = QPushButton("+ Add ROI")

        def add_roi() -> None:
            suffix, accepted = QInputDialog.getText(
                dialog,
                "Add ROI",
                "ROI suffix",
                text=f"ROI{len(self._roi_suffixes) + 1}:",
            )
            if not accepted:
                return
            normalized = self._normalize_roi_suffixes([suffix])
            if not normalized:
                QMessageBox.warning(dialog, "ROIs", "ROI suffix cannot be empty.")
                return
            candidate = normalized[0]
            if candidate in self._roi_suffixes:
                QMessageBox.warning(
                    dialog, "ROIs", f"ROI suffix '{candidate}' already exists."
                )
                return
            if self._use_pv:
                client = self._ensure_roi_client()
                fields = ("MinX", "MinY", "SizeX", "SizeY")
                try:
                    for field in fields:
                        channel = self._roi_field_channel(candidate, field)
                        client.get(channel)
                except Exception:
                    QMessageBox.warning(
                        dialog,
                        "ROIs",
                        f"Cannot connect to ROI suffix '{candidate}'. Verify the IOC is running and the suffix is correct.",  # noqa: E501
                    )
                    return
            self._roi_suffixes.append(candidate)
            self._rebuild_roi_configuration()
            populate_roi_widgets()

        add_btn.clicked.connect(add_roi)
        button_layout.addWidget(add_btn)
        button_layout.addStretch()
        layout.addLayout(button_layout)

        def apply_changes() -> None:
            modified = False
            for idx, suffix_edit in suffix_edits.items():
                new_suffix = suffix_edit.text().strip()
                normalized = self._normalize_roi_suffixes([new_suffix])
                if not normalized:
                    continue
                new_suffix = normalized[0]
                if new_suffix != self._roi_suffixes[idx]:
                    if new_suffix in self._roi_suffixes:
                        QMessageBox.warning(
                            dialog,
                            "ROIs",
                            f"Suffix '{new_suffix}' already used by another ROI.",
                        )
                        continue
                    self._roi_suffixes[idx] = new_suffix
                    modified = True
            if modified:
                self._rebuild_roi_configuration()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(apply_changes)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        dialog.exec()

    def _clear_roi_controls(self) -> None:
        while self._roi_controls_layout.count() > 0:
            item = self._roi_controls_layout.takeAt(0)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._roi_set_buttons.clear()
        self._roi_enable_checks.clear()

    def _rebuild_roi_controls(self) -> None:
        self._clear_roi_controls()
        for idx, _suffix in enumerate(self._roi_suffixes):
            group = QWidget(self._roi_controls_widget)
            group_layout = QHBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(4)

            group_layout.addWidget(QLabel(f"ROI{idx + 1}"))

            set_btn = QPushButton("Set")
            set_btn.setCheckable(True)
            set_btn.setFixedHeight(24)

            # The bool overload; the bare one would drop `checked`. PySide's
            # stub doesn't declare signal overload indexing.
            set_btn.clicked[bool].connect(  # type: ignore[index]
                _weak_slot(self._on_set_roi_button_clicked, idx)
            )
            group_layout.addWidget(set_btn)
            self._roi_set_buttons.append(set_btn)

            enable_check = QCheckBox("Enable")
            enable_check.setChecked(False)

            enable_check.toggled.connect(_weak_slot(self._toggle_roi_visibility, idx))
            group_layout.addWidget(enable_check)
            self._roi_enable_checks.append(enable_check)
            self._roi_controls_layout.addWidget(group)

            if idx < len(self._roi_suffixes) - 1:
                divider = QFrame(self._roi_controls_widget)
                divider.setFrameShape(QFrame.Shape.VLine)
                divider.setFrameShadow(QFrame.Shadow.Sunken)
                divider.setFixedHeight(24)
                self._roi_controls_layout.addWidget(divider)

    def _clear_roi_overlays(self) -> None:
        for model in self._roi_models:
            self._image_plot.removeItem(model.rect)
            if model.label is not None:
                self._image_plot.removeItem(model.label)
        self._roi_models.clear()

    def _rebuild_roi_configuration(self) -> None:
        logger.info("ROI configuration changed to %s", self._roi_suffixes)
        self._exit_set_roi_mode()
        self._active_roi_idx = 0
        self._clear_roi_controls()
        self._clear_roi_overlays()
        self._rebuild_roi_controls()
        self._create_roi_overlays()

    def _normalize_roi_suffixes(self, suffixes: list[str]) -> list[str]:
        normalized: list[str] = []
        for suffix in suffixes:
            value = suffix.strip()
            if not value:
                continue
            normalized.append(value if value.endswith(":") else f"{value}:")
        return normalized

    def _refresh_max_framerate_action_text(self) -> None:
        self._max_framerate_action.setText(f"Max Framerate... ({self._max_fps} FPS)")

    def _set_max_framerate(self, fps: int) -> None:
        self._max_fps = max(1, int(fps))
        interval_ms = max(1, int(round(1000.0 / self._max_fps)))
        self._display_timer.setInterval(interval_ms)
        logger.debug("Max display framerate set to %d FPS", self._max_fps)
        self._refresh_max_framerate_action_text()
        self._refresh_status_bar()

    def _open_max_framerate_dialog(self) -> None:
        fps, accepted = QInputDialog.getInt(
            self,
            "Max Framerate",
            "Maximum display FPS",
            self._max_fps,
            1,
            240,
            1,
        )
        if accepted:
            self._set_max_framerate(fps)

    def _build_image_channel(self) -> str:
        if self._raw_waveform:
            return self._prefix
        return f"{self._prefix}{self._image_suffix}"

    @staticmethod
    def _dtype_min_max(dtype: np.dtype) -> tuple[float, float]:
        if np.issubdtype(dtype, np.integer):
            info = np.iinfo(dtype)
            return float(info.min), float(info.max)
        if np.issubdtype(dtype, np.floating):
            info = np.finfo(dtype)
            return float(info.min), float(info.max)
        return 0.0, 1.0

    def _update_dtype_defaults(self, dtype: np.dtype) -> None:
        if self._data_dtype == dtype:
            return
        self._data_dtype = dtype
        logger.debug("Image dtype is now %s", dtype)
        if self._manual_range_from_init:
            return
        self._manual_min, self._manual_max = self._dtype_min_max(dtype)

    @staticmethod
    def _build_jet_lut(size: int = 256) -> np.ndarray:
        """Create a classic JET lookup table as uint8 RGB values."""
        x = np.linspace(0.0, 1.0, size, dtype=np.float32)
        r = np.clip(1.5 - np.abs(4.0 * x - 3.0), 0.0, 1.0)
        g = np.clip(1.5 - np.abs(4.0 * x - 2.0), 0.0, 1.0)
        b = np.clip(1.5 - np.abs(4.0 * x - 1.0), 0.0, 1.0)
        lut = np.stack((r, g, b), axis=1)
        return (lut * 255).astype(np.uint8)

    def _apply_colormap(self) -> None:
        if self._current_image is not None and self._current_image.ndim == 3:
            if self._colormap_requested and not self._warned_colormap_ignored:
                logger.warning(
                    "Ignoring colormap %r for color image", self._selected_colormap
                )
                self._warned_colormap_ignored = True
            self._clear_lookup_table()
        elif self._selected_colormap == "JET":
            self._image_item.setLookupTable(self._jet_lut)
        else:
            self._clear_lookup_table()

    def _clear_lookup_table(self) -> None:
        # pyqtgraph accepts None to clear the LUT, but its annotation omits it.
        self._image_item.setLookupTable(None)  # type: ignore

    def _select_colormap(self, name: str) -> None:
        # Via the combo, whose currentTextChanged applies the colormap.
        self._colormap_combo.setCurrentText(name)

    def _on_colormap_changed(self, name: str) -> None:
        logger.debug("Colormap set to %s", name)
        self._selected_colormap = name
        self._current_colormap = name
        action = self._colormap_actions.get(name)
        if action is not None:
            action.setChecked(True)
        self._apply_colormap()

    def _on_profile_lines_toggled(self, visible: bool) -> None:
        self._show_profile_lines = visible
        self._show_profile_lines_action.setChecked(visible)
        show = visible and self._current_image is not None
        self._h_image_line.setVisible(show)
        self._v_image_line.setVisible(show)

    # ------------------------------------------------------------------
    # Plot colors
    # ------------------------------------------------------------------

    @property
    def colors(self) -> ViewerColors:
        """The current plot colors."""
        return self._colors

    def set_colors(self, colors: ViewerColors) -> None:
        """Recolor the background, profile plots, profile lines and ROIs.

        Parameters
        ----------
        colors : ViewerColors
            The new colors. Equivalent to accepting the **Colors...** dialog.
        """
        self._colors = colors
        self._glw.setBackground(colors.background)
        for curve in (self._h_profile_curve, self._v_profile_curve):
            curve.setPen(colors.profile_curves)
        for line in (self._h_image_line, self._v_image_line):
            line.setPen(self._profile_line_pen())
        for axis in self._profile_axes:
            self._style_axis(axis)
        for idx, model in enumerate(self._roi_models):
            self._style_roi(idx, model)
        logger.debug("Plot colors set to %s", colors)

    def _profile_line_pen(self) -> QPen:
        return pg.mkPen(self._colors.profile_lines, width=_PROFILE_LINE_WIDTH)

    def _style_axis(self, axis: pg.AxisItem) -> None:
        axis.setPen(self._colors.axes)
        axis.setTextPen(self._colors.axes)

    def _style_roi(self, idx: int, model: _ROIModel) -> None:
        color = self._colors.roi_color(idx)
        model.rect.setPen(pg.mkPen(color, width=_ROI_PEN_WIDTH))
        model.rect.hoverPen = pg.mkPen(
            QColor(color).lighter(_ROI_HOVER_LIGHTNESS), width=_ROI_HOVER_PEN_WIDTH
        )
        if model.label is not None:
            model.label.setColor(color)

    def _open_colors_dialog(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Colors")
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        layout.addLayout(form)

        # One row per ROI; with no ROIs, keep the palette unchanged.
        num_roi_rows = len(self._roi_models)
        pending: dict[str, str] = {}
        swatches: dict[str, QPushButton] = {}

        def load(colors: ViewerColors) -> None:
            pending.update(
                background=colors.background,
                axes=colors.axes,
                profile_curves=colors.profile_curves,
                profile_lines=colors.profile_lines,
            )
            for i in range(num_roi_rows):
                pending[f"roi{i}"] = colors.roi_color(i)
            for key, button in swatches.items():
                paint(key, button)

        def paint(key: str, button: QPushButton) -> None:
            color = QColor(pending[key])
            text = "#000000" if color.lightnessF() > 0.5 else "#ffffff"
            button.setText(color.name())
            button.setStyleSheet(f"background-color: {color.name()}; color: {text};")

        def pick(key: str, title: str) -> None:
            color = QColorDialog.getColor(QColor(pending[key]), dialog, title)
            if color.isValid():
                pending[key] = color.name()
                paint(key, swatches[key])

        rows = [
            ("background", "Background"),
            ("axes", "Profile Axes"),
            ("profile_curves", "Profile Curves"),
            ("profile_lines", "Profile Lines"),
        ] + [(f"roi{i}", f"ROI{i + 1}") for i in range(num_roi_rows)]
        for key, title in rows:
            button = QPushButton()
            button.setObjectName(f"color_{key}")

            def on_click(_checked: bool = False, k: str = key, t: str = title) -> None:
                pick(k, t)

            button.clicked.connect(on_click)
            swatches[key] = button
            form.addRow(title, button)
        load(self._colors)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults
        )
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
            lambda: load(ViewerColors())
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        roi = (
            tuple(pending[f"roi{i}"] for i in range(num_roi_rows))
            if num_roi_rows
            else self._colors.roi
        )
        self.set_colors(
            replace(
                self._colors,
                background=pending["background"],
                axes=pending["axes"],
                profile_curves=pending["profile_curves"],
                profile_lines=pending["profile_lines"],
                roi=roi,
            )
        )

    def _open_scaling_dialog(self) -> None:
        dialog = QDialog(None)
        dialog.setWindowTitle("Scaling Options")

        prev_scale_mode = self._scale_mode
        prev_log_scale = self._log_scale
        prev_manual_min = self._manual_min
        prev_manual_max = self._manual_max
        prev_auto_method = self._auto_method
        prev_auto_percentiles = self._auto_percentiles
        prev_auto_n_sigma = self._auto_n_sigma

        layout = QVBoxLayout(dialog)
        form = QFormLayout()

        auto_radio = QRadioButton("Auto scale")
        manual_radio = QRadioButton("Manual scale")
        auto_radio.setChecked(self._scale_mode == "auto")
        manual_radio.setChecked(self._scale_mode == "manual")

        method_combo = QComboBox()
        method_combo.addItem("Percentile", "percentile")
        method_combo.addItem("Robust n-sigma (median/MAD)", "sigma")
        method_combo.addItem("Min/Max", "minmax")
        method_combo.setCurrentIndex(method_combo.findData(self._auto_method))
        low_pct_edit = QLineEdit(f"{self._auto_percentiles[0]:g}")
        high_pct_edit = QLineEdit(f"{self._auto_percentiles[1]:g}")
        n_sigma_edit = QLineEdit(f"{self._auto_n_sigma:g}")

        log_check = QCheckBox("Log scale")
        log_check.setChecked(self._log_scale)

        min_edit = QLineEdit()
        max_edit = QLineEdit()
        min_val = self._manual_min if self._manual_min is not None else 0.0
        max_val = self._manual_max if self._manual_max is not None else 1.0
        min_edit.setText(str(min_val))
        max_edit.setText(str(max_val))

        def _update_enabled() -> None:
            manual = manual_radio.isChecked()
            method = method_combo.currentData()
            min_edit.setEnabled(manual)
            max_edit.setEnabled(manual)
            method_combo.setEnabled(not manual)
            low_pct_edit.setEnabled(not manual and method == "percentile")
            high_pct_edit.setEnabled(not manual and method == "percentile")
            n_sigma_edit.setEnabled(not manual and method == "sigma")

        _update_enabled()
        auto_radio.toggled.connect(_update_enabled)
        manual_radio.toggled.connect(_update_enabled)
        method_combo.currentIndexChanged.connect(_update_enabled)

        def _refresh_preview() -> None:
            if self._current_image is not None:
                self._pending_image = self._current_image
                self._refresh_display()

        def _apply_from_controls(show_error: bool) -> bool:
            def _fail(message: str) -> bool:
                if show_error:
                    QMessageBox.warning(self, "Scaling Options", message)
                return False

            next_log_scale = log_check.isChecked()
            next_scale_mode = "manual" if manual_radio.isChecked() else "auto"
            next_auto_method = method_combo.currentData()

            next_manual_min = self._manual_min
            next_manual_max = self._manual_max
            next_percentiles = self._auto_percentiles
            next_n_sigma = self._auto_n_sigma
            if next_scale_mode == "manual":
                try:
                    next_manual_min = float(min_edit.text().strip())
                    next_manual_max = float(max_edit.text().strip())
                except ValueError:
                    return _fail("Manual min/max must be numeric values.")
                if next_manual_min >= next_manual_max:
                    return _fail("Manual min must be less than manual max.")
            elif next_auto_method == "percentile":
                try:
                    low = float(low_pct_edit.text().strip())
                    high = float(high_pct_edit.text().strip())
                except ValueError:
                    return _fail("Percentiles must be numeric values.")
                if not 0.0 <= low < high <= 100.0:
                    return _fail("Percentiles must satisfy 0 <= low < high <= 100.")
                next_percentiles = (low, high)
            elif next_auto_method == "sigma":
                try:
                    next_n_sigma = float(n_sigma_edit.text().strip())
                except ValueError:
                    return _fail("N sigma must be a numeric value.")
                if next_n_sigma <= 0.0:
                    return _fail("N sigma must be greater than 0.")

            self._log_scale = next_log_scale
            self._scale_mode = next_scale_mode
            if next_scale_mode == "manual":
                self._manual_min = next_manual_min
                self._manual_max = next_manual_max
            else:
                self._auto_method = next_auto_method
                self._auto_percentiles = next_percentiles
                self._auto_n_sigma = next_n_sigma
            _refresh_preview()
            return True

        def _on_preview_change() -> None:
            _apply_from_controls(show_error=False)

        def _on_accept() -> None:
            if _apply_from_controls(show_error=True):
                logger.info(
                    "Scaling set to %s (log=%s, method=%s, percentiles=%s, "
                    "n_sigma=%s, manual=%s..%s)",
                    self._scale_mode,
                    self._log_scale,
                    self._auto_method,
                    self._auto_percentiles,
                    self._auto_n_sigma,
                    self._manual_min,
                    self._manual_max,
                )
                dialog.accept()

        auto_radio.toggled.connect(_on_preview_change)
        manual_radio.toggled.connect(_on_preview_change)
        log_check.toggled.connect(_on_preview_change)
        min_edit.textChanged.connect(_on_preview_change)
        max_edit.textChanged.connect(_on_preview_change)
        method_combo.currentIndexChanged.connect(_on_preview_change)
        low_pct_edit.textChanged.connect(_on_preview_change)
        high_pct_edit.textChanged.connect(_on_preview_change)
        n_sigma_edit.textChanged.connect(_on_preview_change)

        form.addRow(auto_radio)
        form.addRow("Auto Method", method_combo)
        form.addRow("Low Percentile", low_pct_edit)
        form.addRow("High Percentile", high_pct_edit)
        form.addRow("N Sigma", n_sigma_edit)
        form.addRow(manual_radio)
        form.addRow("Manual Min", min_edit)
        form.addRow("Manual Max", max_edit)
        form.addRow(log_check)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(_on_accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._scale_mode = prev_scale_mode
            self._log_scale = prev_log_scale
            self._manual_min = prev_manual_min
            self._manual_max = prev_manual_max
            self._auto_method = prev_auto_method
            self._auto_percentiles = prev_auto_percentiles
            self._auto_n_sigma = prev_auto_n_sigma
            _refresh_preview()
            return

    def _transform_for_scaling(self, image: np.ndarray) -> np.ndarray:
        if not self._log_scale:
            return image
        return np.log1p(np.clip(image, a_min=0.0, a_max=None))

    @staticmethod
    def _auto_levels(
        image: np.ndarray,
        method: str = "percentile",
        percentiles: tuple[float, float] = _AUTO_SCALE_PERCENTILES,
        n_sigma: float = _AUTO_SCALE_N_SIGMA,
    ) -> tuple[float, float]:
        if method == "minmax":
            # Use every pixel; sampling could miss the true extremes.
            return float(np.min(image)), float(np.max(image))
        flat = image.reshape(-1)
        step = max(1, flat.size // _AUTO_SCALE_MAX_SAMPLES)
        sample = flat[::step]
        sample = sample[np.isfinite(sample)]
        if sample.size == 0:
            return 0.0, 1.0
        if method == "sigma":
            median = np.median(sample)
            sigma = 1.4826 * np.median(np.abs(sample - median))
            lo, hi = median - n_sigma * sigma, median + n_sigma * sigma
        else:
            lo, hi = np.percentile(sample, percentiles)
        if hi <= lo:
            # Mostly uniform frame; the range collapses, so fall back to min/max.
            lo, hi = np.min(sample), np.max(sample)
        return float(lo), float(hi)

    def _manual_levels(self) -> tuple[float, float] | None:
        if not self._manual_scaling_enabled and self._scale_mode != "manual":
            return None
        if self._manual_min is None or self._manual_max is None:
            return None
        if not self._log_scale:
            return self._manual_min, self._manual_max
        return float(np.log1p(max(self._manual_min, 0.0))), float(
            np.log1p(max(self._manual_max, 0.0))
        )

    def _roi_field_channel(self, suffix: str, field: str) -> str:
        return f"{self._prefix}{suffix}{field}"

    def _set_active_roi(self, idx: int) -> None:
        self._active_roi_idx = idx

    def _set_roi_mode_enabled(self, enabled: bool) -> None:
        logger.debug(
            "Set-ROI mode %s for ROI%d",
            "entered" if enabled else "exited",
            self._active_roi_idx + 1,
        )
        self._set_roi_mode = enabled
        self._roi_set_mode_active = enabled
        self._image_vb.set_roi_drag_mode(enabled)
        if enabled:
            self._status_label.setText(
                f"Set ROI mode: right-drag to define ROI{self._active_roi_idx + 1}"
            )
        else:
            self._refresh_status_bar()

    def _on_set_roi_button_clicked(self, idx: int, checked: bool) -> None:
        if checked:
            self._set_active_roi(idx)
            for i, btn in enumerate(self._roi_set_buttons):
                if i != idx:
                    btn.setChecked(False)
            self._set_roi_mode_enabled(True)
            return
        self._set_roi_mode_enabled(False)

    def _exit_set_roi_mode(self) -> None:
        self._set_roi_mode_enabled(False)
        for btn in self._roi_set_buttons:
            btn.setChecked(False)

    def _toggle_roi_visibility(self, idx: int, visible: bool) -> None:
        if not (0 <= idx < len(self._roi_models)):
            return
        if visible:
            if self._use_pv:
                can_enable, reason = self._load_roi_from_ioc(idx)
            elif self._current_image is None:
                can_enable = False
                reason = f"Cannot enable ROI{idx + 1} before first image frame"
            else:
                can_enable, reason = True, ""
            if not can_enable:
                logger.warning("%s", reason)
                self._set_roi_checkbox(idx, False)
                self._status_label.setText(reason)
                self._show_roi_warning(reason)
                return
        model = self._roi_models[idx]
        model.visible = visible
        logger.info("ROI%d %s", idx + 1, "enabled" if visible else "disabled")
        model.rect.setVisible(visible)
        if model.label is not None:
            model.label.setVisible(visible and self._show_roi_labels)
        self._set_roi_checkbox(idx, visible)

    def _set_roi_checkbox(
        self, idx: int, checked: bool, *, block_signal: bool = False
    ) -> None:
        if 0 <= idx < len(self._roi_enable_checks):
            check = self._roi_enable_checks[idx]
            if check.isChecked() != checked:
                if block_signal:
                    check.blockSignals(True)
                check.setChecked(checked)
                if block_signal:
                    check.blockSignals(False)

    def _show_roi_warning(self, message: str) -> None:
        QMessageBox.warning(self, "ROI Warning", message)

    def _load_roi_from_ioc(self, idx: int) -> tuple[bool, str]:
        if self._current_image is None:
            suffix = self._roi_models[idx].suffix
            return False, f"Cannot enable {suffix} before first image frame"

        rows, cols = self._current_image.shape[:2]
        suffix = self._roi_models[idx].suffix
        client = self._ensure_roi_client()
        fields = ("MinX", "MinY", "SizeX", "SizeY")
        try:
            values = [
                int(
                    cast(
                        SupportsInt, client.get(self._roi_field_channel(suffix, field))
                    )
                )
                for field in fields
            ]
        except Exception:
            logger.exception("Failed to read ROI settings for %s", suffix)
            return False, f"Failed to read ROI{idx + 1} settings from IOC"

        src_min_x, src_min_y, size_x, size_y = values
        logger.debug(
            "Read %s from IOC: min=(%d, %d) size=(%d, %d)",
            suffix,
            src_min_x,
            src_min_y,
            size_x,
            size_y,
        )
        if size_x <= 0 or size_y <= 0:
            return (
                False,
                f"Cannot enable ROI{idx + 1}: ROI size ({size_x}x{size_y}) is invalid. Set ROI first.",  # noqa: E501
            )
        if size_x > cols or size_y > rows:
            return (
                False,
                f"Cannot enable ROI{idx + 1}: ROI size ({size_x}x{size_y}) exceeds image ({cols}x{rows}). Set ROI first.",  # noqa: E501
            )
        if (
            src_min_x < 0
            or src_min_y < 0
            or src_min_x + size_x > cols
            or src_min_y + size_y > rows
        ):
            return (
                False,
                f"Cannot enable ROI{idx + 1}: ROI bounds are outside image ({cols}x{rows}). Set ROI first.",  # noqa: E501
            )

        rect = self._roi_models[idx].rect
        rect.setPos((src_min_x, src_min_y), update=False, finish=False)
        rect.setSize((size_x, size_y), update=False, finish=False)
        self._update_roi_label_position(idx)
        return True, ""

    def _create_roi_overlays(self) -> None:
        for idx, suffix in enumerate(self._roi_suffixes):
            rect = pg.RectROI([0, 0], [20, 20], movable=True)
            rect.addScaleHandle([0.5, 0.0], [0.5, 1.0])
            rect.addScaleHandle([0.5, 1.0], [0.5, 0.0])
            rect.addScaleHandle([0.0, 0.5], [1.0, 0.5])
            rect.addScaleHandle([1.0, 0.5], [0.0, 0.5])

            rect.sigRegionChanged.connect(
                _weak_slot(self._on_roi_region_changed, idx, forward=False)
            )
            rect.setVisible(False)
            self._image_plot.addItem(rect)

            label = pg.TextItem(f"ROI{idx + 1}")
            label.setVisible(False)
            self._image_plot.addItem(label)

            model = _ROIModel(suffix=suffix, rect=rect, label=label, visible=False)
            self._style_roi(idx, model)
            self._roi_models.append(model)

    def _ensure_roi_client(self) -> _EpicsClient:
        if self._roi_client is None:
            self._roi_client = _EpicsClient(self._use_ca)
            logger.debug("Created %s client for ROI PVs", self._roi_client.protocol)
        return self._roi_client

    def _write_roi(
        self, idx: int, min_x: int, min_y: int, size_x: int, size_y: int
    ) -> None:
        if not self._use_pv or not (0 <= idx < len(self._roi_models)):
            return
        if self._current_image is None:
            return
        suffix = self._roi_models[idx].suffix
        client = self._ensure_roi_client()
        updates = {
            "MinX": int(min_x),
            "MinY": int(min_y),
            "SizeX": int(size_x),
            "SizeY": int(size_y),
        }
        logger.debug("Writing %s to IOC: %s", suffix, updates)
        for field, value in updates.items():
            channel = self._roi_field_channel(suffix, field)
            try:
                client.put(channel, value)
            except Exception:
                logger.exception("Failed to write %s=%s", channel, value)

    def _on_roi_region_changed(self, idx: int) -> None:
        if self._current_image is None:
            return
        rows, cols = self._current_image.shape[:2]
        rect = self._roi_models[idx].rect
        pos = rect.pos()
        size = rect.size()
        x0 = int(np.clip(round(pos.x()), 0, max(cols - 1, 0)))
        y0 = int(np.clip(round(pos.y()), 0, max(rows - 1, 0)))
        size_x = int(np.clip(round(size.x()), 1, max(cols - x0, 1)))
        size_y = int(np.clip(round(size.y()), 1, max(rows - y0, 1)))
        rect.setPos((x0, y0), update=False, finish=False)
        rect.setSize((size_x, size_y), update=False, finish=False)
        self._update_roi_label_position(idx)
        self._write_roi(idx, x0, y0, size_x, size_y)

    def _update_roi_label_position(self, idx: int) -> None:
        if not (0 <= idx < len(self._roi_models)):
            return
        model = self._roi_models[idx]
        if model.label is None:
            return
        rect = model.rect
        pos = rect.pos()
        model.label.setPos(pos.x() + 5, pos.y() + 5)

    def _on_set_roi_rectangle(self, x0: float, x1: float, y0: float, y1: float) -> None:
        if self._current_image is None:
            return
        if not (0 <= self._active_roi_idx < len(self._roi_models)):
            return
        rows, cols = self._current_image.shape[:2]
        left = int(np.clip(round(min(x0, x1)), 0, max(cols - 1, 0)))
        right = int(np.clip(round(max(x0, x1)), 0, max(cols - 1, 0)))
        top = int(np.clip(round(min(y0, y1)), 0, max(rows - 1, 0)))
        bottom = int(np.clip(round(max(y0, y1)), 0, max(rows - 1, 0)))
        size_x = max(1, right - left + 1)
        size_y = max(1, bottom - top + 1)

        model = self._roi_models[self._active_roi_idx]
        model.rect.setPos((left, top), update=False, finish=False)
        model.rect.setSize((size_x, size_y), update=False, finish=False)
        model.visible = True
        model.rect.setVisible(True)
        if model.label is not None:
            model.label.setVisible(self._show_roi_labels)
            self._update_roi_label_position(self._active_roi_idx)
        self._set_roi_checkbox(self._active_roi_idx, True, block_signal=True)
        self._write_roi(self._active_roi_idx, left, top, size_x, size_y)
        self._exit_set_roi_mode()

    # ------------------------------------------------------------------
    # Crosshair interaction — image lines
    # ------------------------------------------------------------------

    def _on_image_h_line_moved(self) -> None:
        if self._updating_crosshair or self._current_image is None:
            return
        rows = self._current_image.shape[0]
        # value() is a scalar for horizontal/vertical lines. Lines sit on the
        # bottom/right edge of the profiled pixel, so at row 0 the line is
        # inside the image rather than on its border.
        row = cast(float, self._h_image_line.value())
        self._cross_row = int(np.clip(round(row) - _LINE_OFFSET, 0, rows - 1))
        self._updating_crosshair = True
        self._h_image_line.setValue(self._cross_row + _LINE_OFFSET)
        self._updating_crosshair = False
        self._sync_crosshairs_from_image()

    def _on_image_v_line_moved(self) -> None:
        if self._updating_crosshair or self._current_image is None:
            return
        cols = self._current_image.shape[1]
        col = cast(float, self._v_image_line.value())
        self._cross_col = int(np.clip(round(col) - _LINE_OFFSET, 0, cols - 1))
        self._updating_crosshair = True
        self._v_image_line.setValue(self._cross_col + _LINE_OFFSET)
        self._updating_crosshair = False
        self._sync_crosshairs_from_image()

    def _sync_crosshairs_from_image(self) -> None:
        self._update_profiles()

    # ------------------------------------------------------------------
    # Profile updates
    # ------------------------------------------------------------------

    def _update_profiles(self) -> None:
        if self._current_image is None:
            return
        img = self._current_image
        rows, cols = img.shape[:2]

        row = np.clip(self._cross_row, 0, rows - 1)
        col = np.clip(self._cross_col, 0, cols - 1)

        h_profile = img[row, :]
        v_profile = img[:, col]
        if img.ndim == 3:
            h_profile = h_profile.mean(axis=-1)
            v_profile = v_profile.mean(axis=-1)

        self._h_profile_curve.setData(np.arange(cols), h_profile)

        self._v_profile_curve.setData(v_profile, np.arange(rows))

    # ------------------------------------------------------------------
    # Connect / disconnect
    # ------------------------------------------------------------------

    def connect_stream(self) -> None:
        """Subscribe to the image PV and start updating the display.

        Uses the prefix currently in the prefix field. Does nothing if the
        prefix (or, for NTNDArrays, the image suffix) is empty. In callback
        mode (``push_frame`` given) only frames from :meth:`push_frame` are
        accepted. While connected, visible camera controls follow the cam
        PVs they're backed by. Equivalent to pressing
        **Connect**.
        """
        if self._use_pv:
            prefix = self._prefix_edit.text().strip()
            image_suffix = self._image_suffix.strip()
            if not prefix or (not self._raw_waveform and not image_suffix):
                logger.debug("Not starting: prefix or image suffix is empty")
                return
            self._prefix = prefix
            self._image_suffix = image_suffix
            channel = self._build_image_channel()
            self._provider.channel_name = channel
            self._provider.start()
            status = f"Subscribed to {channel}"
        else:
            self._prefix = self._prefix_edit.text().strip()
            status = "Waiting for frames"
            # No PV to watch, so the indicator follows Connect/Disconnect.
            self._connected = True
            self._indicator.set_connected(True)
        logger.info("Viewer connected: %s", status)
        self._running = True
        self._fps_last_time = time.monotonic()
        self._fps_frame_count = 0
        self._fps = 0.0
        self._connect_btn.setEnabled(False)
        self._disconnect_btn.setEnabled(True)
        self._prefix_edit.setEnabled(False)
        self._image_suffix_action.setEnabled(False)
        self._roi_management_action.setEnabled(False)
        self._display_timer.start()
        self._status_label.setText(status)
        self._sync_camera_pvs()

    def disconnect_stream(self) -> None:
        """Unsubscribe from the image PV and stop updating the display.

        Also stops following the cam PVs. Safe to call when not connected.
        Equivalent to pressing **Disconnect**.
        """
        if self._running:
            logger.info("Viewer disconnected")
        self._running = False
        if self._use_pv:
            self._provider.stop()
        self._display_timer.stop()
        self._connect_btn.setEnabled(True)
        self._disconnect_btn.setEnabled(False)
        self._prefix_edit.setEnabled(True)
        self._image_suffix_action.setEnabled(True)
        self._roi_management_action.setEnabled(True)
        self._connected = False
        self._indicator.set_connected(False)
        self._fps = 0.0
        self._fps_frame_count = 0
        self._update_hover_value()
        self._refresh_status_bar()
        self._sync_camera_pvs()

    # ------------------------------------------------------------------
    # Camera controls
    # ------------------------------------------------------------------

    @property
    def camera_controls_visible(self) -> bool:
        """Whether the camera controls bar is shown."""
        return self._show_camera_controls

    def set_camera_controls_visible(self, visible: bool) -> None:
        """Show or hide the camera controls bar.

        Equivalent to toggling **Show Camera Controls** in the Settings menu.
        Hidden controls stop following the cam PVs.
        """
        self._show_camera_controls = visible
        self._show_camera_controls_action.setChecked(visible)
        self._sync_camera_pvs()

    def set_camera_readbacks(
        self,
        *,
        exposure_time: float | None = None,
        image_mode: str | None = None,
        trigger_mode: str | None = None,
        num_images: int | None = None,
        num_images_counter: int | None = None,
        acquiring: bool | None = None,
    ) -> None:
        """Update the camera controls' readbacks from outside.

        Meant for callback-backed ``camera_controls``, to report the camera's
        actual state after a setpoint callback or any other change. Safe to
        call from any thread. Arguments left as ``None`` keep their current
        readback.

        Parameters
        ----------
        exposure_time : float or None, optional
            Exposure time in seconds.
        image_mode : str or None, optional
            Current image mode, e.g. ``"Continuous"``.
        trigger_mode : str or None, optional
            Current trigger mode, e.g. ``"Internal"``.
        num_images : int or None, optional
            Number of images per acquisition.
        num_images_counter : int or None, optional
            Images acquired so far in the current acquisition, shown in the
            status bar. Report ``0`` when a new acquisition starts, as
            areaDetector drivers do.
        acquiring : bool or None, optional
            Whether the camera is acquiring; switches the Acquire/Stop toggle.
        """
        values = {
            EXPOSURE_TIME: None if exposure_time is None else float(exposure_time),
            IMAGE_MODE: None if image_mode is None else str(image_mode),
            TRIGGER_MODE: None if trigger_mode is None else str(trigger_mode),
            NUM_IMAGES: None if num_images is None else int(num_images),
            NUM_IMAGES_COUNTER: (
                None if num_images_counter is None else int(num_images_counter)
            ),
            ACQUIRING: None if acquiring is None else bool(acquiring),
        }
        self._camera_readbacks.emit(
            {key: value for key, value in values.items() if value is not None}
        )

    @property
    def camera_controls(self) -> CameraControls:
        """What backs each camera control; PV names are prefix suffixes.

        The ``camera_controls`` given at construction, or the areaDetector
        cam PVs at ``cam_suffix``.
        """
        if self._camera_controls_spec is not None:
            return self._camera_controls_spec
        return CameraControls.for_area_detector(self._cam_suffix)

    def _sync_camera_pvs(self) -> None:
        """Follow camera PVs only while connected with the controls shown."""
        # Resolved on each connect, so they follow prefix changes.
        pvs = {
            key: pv.with_prefix(self._prefix)
            for key, pv in self.camera_controls.pvs().items()
        }
        should_follow = self._running and self._show_camera_controls and bool(pvs)
        if should_follow and not self._camera_pvs.active:
            self._camera_pvs.start(pvs, use_ca=self._use_ca)
        elif not should_follow and self._camera_pvs.active:
            followed = self._camera_pvs.pvs
            self._camera_pvs.stop()
            # Only PV readbacks go stale; callback ones are reported from outside.
            self._on_camera_readbacks(dict.fromkeys(followed))
        self._refresh_camera_controls()

    def _on_camera_readbacks(self, values: Mapping[str, object]) -> None:
        # The image counter is shown in the status bar, not the camera bar.
        bar_values = {k: v for k, v in values.items() if k != NUM_IMAGES_COUNTER}
        if bar_values:
            self._camera_bar.update_readbacks(bar_values)
        if ACQUIRING in values or NUM_IMAGES_COUNTER in values:
            if ACQUIRING in values:
                acquiring = values[ACQUIRING]
                self._camera_acquiring = None if acquiring is None else bool(acquiring)
            if NUM_IMAGES_COUNTER in values:
                count = values[NUM_IMAGES_COUNTER]
                self._camera_image_count = None if count is None else int(count)  # type: ignore[call-overload]
            self._refresh_status_bar()

    def _refresh_camera_controls(self) -> None:
        """Show only configured controls; PV-backed ones work while followed."""
        controls = self.camera_controls
        shown = {key: controls.source(key) is not None for key in SETPOINT_KEYS}
        enabled = {
            key: self._camera_pvs.active
            if isinstance(controls.source(key), CameraPV)
            else shown[key]
            for key in SETPOINT_KEYS
        }
        self._camera_bar.set_controls_shown(shown)
        self._camera_bar.set_controls_enabled(enabled)
        # An empty bar would just be a blank row.
        self._camera_bar.setVisible(self._show_camera_controls and any(shown.values()))

    def _on_camera_setpoint(self, key: str, value: object) -> None:
        logger.info("Camera %s set to %s", key, value)
        source = self.camera_controls.source(key)
        if isinstance(source, CameraPV):
            self._camera_pvs.put(key, value)
        elif source is not None:
            try:
                source(value)
            except Exception:
                logger.exception("Camera %s callback failed", key)

    # ------------------------------------------------------------------
    # Frame / disconnect handling
    # ------------------------------------------------------------------

    def push_frame(self, image: np.ndarray) -> None:
        """Display ``image`` directly, bypassing CA and PVA.

        Intended to be registered as a hook/callback with an in-process data
        source. Safe to call from any thread; the frame is copied and shown
        on the Qt main thread, subject to the max framerate. Frames are
        dropped while the viewer is stopped.

        Parameters
        ----------
        image : numpy.ndarray
            ``(rows, cols)`` mono or ``(rows, cols, 3)`` RGB image.

        Raises
        ------
        ValueError
            If ``image`` does not have a supported shape.
        """
        if not self._running:
            return
        frame = np.array(image, copy=True)
        if not (frame.ndim == 2 or (frame.ndim == 3 and frame.shape[2] == 3)):
            raise ValueError(
                "image must have shape (rows, cols) or (rows, cols, 3), "
                f"got {frame.shape}"
            )
        if frame.size == 0:
            raise ValueError("image must not be empty")
        self._pushed_frame.emit(frame)

    def _on_pushed_frame(self, image: np.ndarray) -> None:
        # Re-check: frames queued before stop() may still arrive.
        if self._running:
            self._on_new_frame(image)

    def _on_new_frame(self, image: np.ndarray) -> None:
        self._pending_image = image
        # With PVs, the indicator shows that frames are arriving.
        if self._use_pv and not self._connected:
            self._connected = True
            self._indicator.set_connected(True)

    def _refresh_display(self) -> None:
        image = self._pending_image
        if image is None:
            return
        self._fps_frame_count += 1
        self._pending_image = None
        previous = self._current_image
        first_image = previous is None
        shape_changed = previous is None or previous.shape[:2] != image.shape[:2]
        self._update_dtype_defaults(image.dtype)
        self._current_image = image
        image = self._current_image

        # Set image data on the ImageItem.
        # pyqtgraph doesn't natively handle all dtypes (e.g. int64, uint64),
        # so convert to float32 and provide explicit levels.
        if image.dtype != np.float32:
            display = image.astype(np.float32)
        else:
            display = image.copy()
        display = self._transform_for_scaling(display)
        levels = self._manual_levels() if self._scale_mode == "manual" else None
        if levels is None:
            levels = self._auto_levels(
                display,
                self._auto_method,
                self._auto_percentiles,
                self._auto_n_sigma,
            )
        if levels[0] >= levels[1]:
            levels = (levels[0], levels[0] + 1.0)
        self._image_item.setImage(display, levels=levels)
        self._apply_colormap()

        rows, cols = image.shape[:2]

        if shape_changed:
            if previous is None:
                logger.info("First image: %dx%d %s", cols, rows, image.dtype)
            else:
                prev_rows, prev_cols = previous.shape[:2]
                logger.info(
                    "Image size changed from %dx%d to %dx%d",
                    prev_cols,
                    prev_rows,
                    cols,
                    rows,
                )
            # Limits first so stale ones don't clamp the new range.
            self._image_vb.setLimits(
                xMin=0,
                xMax=cols,
                yMin=0,
                yMax=rows,
            )
            self._h_profile_plot.getViewBox().setLimits(xMin=0, xMax=cols)
            self._v_profile_plot.getViewBox().setLimits(yMin=0, yMax=rows)

            self._image_vb.setXRange(0, cols, padding=0)
            self._image_vb.setYRange(0, rows, padding=0)
            self._h_profile_plot.getViewBox().setXRange(0, cols, padding=0)
            self._v_profile_plot.getViewBox().setYRange(0, rows, padding=0)

            self._updating_crosshair = True
            self._h_image_line.setBounds((_LINE_OFFSET, rows - 1 + _LINE_OFFSET))
            self._v_image_line.setBounds((_LINE_OFFSET, cols - 1 + _LINE_OFFSET))
            self._updating_crosshair = False
            self._cross_row = min(self._cross_row, rows - 1)
            self._cross_col = min(self._cross_col, cols - 1)

        if first_image:
            if self._auto_resize_on_first_image:
                # Profile plots use 1/6 of each axis (stretch 5:1), so scale up
                # to keep the image area near the target pixel size.
                screen = self.screen().availableGeometry()
                max_w = screen.width()
                max_h = screen.height()
                overhead_h = 80  # controls bar + status bar
                for scale in (1.0, 0.75, 0.5, 0.25):
                    img_w = int(cols * scale)
                    img_h = int(rows * scale)
                    win_w = int(img_w * 6 / 5)
                    win_h = int(img_h * 6 / 5) + overhead_h
                    if win_w <= max_w and win_h <= max_h:
                        break
                self.resize(win_w, win_h)

            self._cross_row = 0
            self._cross_col = 0
            self._updating_crosshair = True
            self._h_image_line.setValue(_LINE_OFFSET)
            self._v_image_line.setValue(_LINE_OFFSET)
            self._updating_crosshair = False
            self._h_image_line.setVisible(self._show_profile_lines)
            self._v_image_line.setVisible(self._show_profile_lines)

        if shape_changed and self._preserve_aspect_ratio:
            self._fit_aspect_ratio()
            self._reset_image_range()

        self._update_profiles()
        self._update_hover_value()

        now = time.monotonic()
        elapsed = now - self._fps_last_time
        if elapsed >= 1.0:
            self._fps = self._fps_frame_count / elapsed
            self._fps_frame_count = 0
            self._fps_last_time = now
        self._refresh_status_bar()

    def _on_disconnected(self) -> None:
        logger.debug("Marking viewer disconnected")
        self._connected = False
        self._indicator.set_connected(False)
        self._status_label.setText("Disconnected")

    def _on_no_image(self) -> None:
        channel = self._build_image_channel()
        message = f"Warning: {channel} has no image data yet"
        if self._status_label.text() != message:
            logger.warning("%s has no image data yet", channel)
            self._status_label.setText(message)

    @property
    def image_shape(self) -> tuple[int, int] | None:
        """``(rows, cols)`` of the image currently shown, or ``None`` before the
        first frame.

        Color images report their pixel dimensions, without the channel axis.
        Click hooks get ``0 <= x < cols`` and ``0 <= y < rows``, and run on the
        Qt main thread, as does every image update, so the shape read inside a
        hook matches the clicked image.
        """
        if self._current_image is None:
            return None
        rows, cols = self._current_image.shape[:2]
        return int(rows), int(cols)

    def add_click_hook(self, hook: Callable[[int, int], object]) -> None:
        """Call ``hook(x, y)`` whenever the image is left-clicked.

        ``x`` and ``y`` are the integer pixel column and row of the click,
        with (0, 0) at the top-left pixel; :attr:`image_shape` gives the
        image size. Clicks outside the image, on ROIs or crosshair lines, or
        before the first frame are ignored. Hooks run on the Qt main thread.
        """
        self._click_hooks.append(hook)
        logger.debug("Added click hook %r", hook)

    def remove_click_hook(self, hook: Callable[[int, int], object]) -> None:
        """Remove a hook added with :meth:`add_click_hook`."""
        self._click_hooks.remove(hook)
        logger.debug("Removed click hook %r", hook)

    def add_drag_hook(
        self, hook: Callable[[DragState, int, int, int, int], object]
    ) -> None:
        """Call ``hook(state, x, y, dx, dy)`` while the image is left-dragged.

        ``state`` is :attr:`DragState.START` when the drag begins, then
        :attr:`DragState.MOVE` as the mouse moves, and :attr:`DragState.FINISH`
        once when the button is released. ``x`` and ``y`` are the integer
        pixel column and row where the drag started, like :meth:`add_click_hook`,
        and ``dx`` and ``dy`` the whole-pixel offset of the mouse from there
        (positive right and down). They may point outside the image if the
        mouse leaves it.

        While any drag hook is registered, left-drags that start on the image
        go to the hooks instead of panning it; drags that start off the image
        (when zoomed out), on ROIs or on crosshair lines behave as usual.
        Scroll-wheel zoom and double-click reset are unaffected. Hooks run on
        the Qt main thread.
        """
        self._drag_hooks.append(hook)
        self._image_vb.set_image_drag_target(self._image_item)
        logger.debug("Added drag hook %r", hook)

    def remove_drag_hook(
        self, hook: Callable[[DragState, int, int, int, int], object]
    ) -> None:
        """Remove a hook added with :meth:`add_drag_hook`.

        Left-drag pans the image again once no drag hooks remain.
        """
        self._drag_hooks.remove(hook)
        if not self._drag_hooks:
            self._image_vb.set_image_drag_target(None)
        logger.debug("Removed drag hook %r", hook)

    def _on_image_drag(
        self, state: DragState, start: QPointF, current: QPointF
    ) -> None:
        x, y = int(np.floor(start.x())), int(np.floor(start.y()))
        dx = int(np.floor(current.x())) - x
        dy = int(np.floor(current.y())) - y
        for hook in list(self._drag_hooks):
            try:
                hook(state, x, y, dx, dy)
            except Exception:
                logger.exception("Drag hook %r failed", hook)

    @property
    def image_view_box(self) -> pg.ViewBox:
        """The view box the image is drawn in.

        Items added to it use image pixel coordinates, as :attr:`current_image`,
        click hooks and drag hooks do: (0, 0) at the top-left pixel, x along
        columns, y along rows. Pixel ``(x, y)`` covers ``x..x+1`` and
        ``y..y+1``, so its center is at ``(x + 0.5, y + 0.5)``. Add overlays
        with ``addItem(item, ignoreBounds=True)`` so that double-click reset
        still zooms to the image rather than to them.
        """
        return self._image_vb

    @property
    def current_image(self) -> np.ndarray | None:
        """The image currently shown, as a read-only array, or ``None``.

        The frame is as received, in its original dtype and before any
        scaling or colormap: ``(rows, cols)`` for mono or ``(rows, cols, 3)``
        for RGB images. ``None`` before the first frame. It is a read-only
        view rather than a copy, so reading it is free; writing to it raises
        ``ValueError``, and ``.copy()`` gives a writable array. New frames
        replace the image instead of overwriting it, so an array read earlier
        keeps its contents. Read it from the Qt main thread, which is also
        where click and drag hooks run.
        """
        if self._current_image is None:
            return None
        # A view, not a copy: the viewer never changes a frame in place.
        view = self._current_image.view()
        view.flags.writeable = False
        return view

    def _on_mouse_clicked(self, event: MouseClickEvent) -> None:
        if not self._click_hooks or self._current_image is None:
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        # When zoomed, clicks on neighbouring plots can still map inside the image.
        if not self._image_vb.sceneBoundingRect().contains(event.scenePos()):
            return
        if self._click_hits_overlay(event.scenePos()):
            return
        point: QPointF = self._image_vb.mapSceneToView(event.scenePos())
        x, y = int(np.floor(point.x())), int(np.floor(point.y()))
        rows, cols = self._current_image.shape[:2]
        if not (0 <= x < cols and 0 <= y < rows):
            return
        for hook in list(self._click_hooks):
            try:
                hook(x, y)
            except Exception:
                logger.exception("Click hook %r failed", hook)

    def _click_hits_overlay(self, pos: QPointF) -> bool:
        """Whether ``pos`` is on a visible ROI (or its handles) or crosshair line."""
        lines = (self._h_image_line, self._v_image_line)
        for item in self._glw.scene().items(pos):
            while item is not None:
                if item.isVisible() and (
                    isinstance(item, pg.ROI) or any(item is line for line in lines)
                ):
                    return True
                item = item.parentItem()
        return False

    def _on_mouse_moved(self, args: tuple[QPointF]) -> None:
        pos = args[0]
        if not self._image_plot.sceneBoundingRect().contains(pos):
            self._hover_x = -1
            self._hover_y = -1
            self._hover_pos = ""
            self._refresh_status_bar()
            return
        mouse_point: QPointF = self._image_vb.mapSceneToView(pos)
        self._hover_x = int(mouse_point.x())
        self._hover_y = int(mouse_point.y())
        self._update_hover_value()
        self._refresh_status_bar()

    def _update_hover_value(self) -> None:
        if self._current_image is None or self._hover_x < 0:
            self._hover_pos = ""
            return
        rows, cols = self._current_image.shape[:2]
        x, y = self._hover_x, self._hover_y
        if 0 <= x < cols and 0 <= y < rows:
            val = self._current_image[y, x]
            self._hover_pos = f" | x={x} y={y} val={val}"
        else:
            self._hover_pos = ""

    def _refresh_status_bar(self) -> None:
        if self._current_image is None:
            return
        img = self._current_image
        # Camera parts are only shown once a readback reports them.
        camera_parts = []
        if self._camera_acquiring is not None:
            camera_parts.append("Acquiring" if self._camera_acquiring else "Idle")
        if self._camera_image_count is not None:
            count = self._camera_image_count
            camera_parts.append(f"{count} image{'' if count == 1 else 's'}")
        camera_state = "".join(f"{part} | " for part in camera_parts)
        self._status_label.setText(
            f"{camera_state}{self._fps:.1f} FPS | {img.shape} {img.dtype}"
            f"{self._hover_pos}"
        )

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """Stop the image and camera monitors and close the ROI PV context."""
        logger.debug("Closing viewer")
        self._display_timer.stop()
        self._provider.stop()
        self._camera_pvs.stop()
        if self._roi_client is not None:
            self._roi_client.close()
            self._roi_client = None
        super().closeEvent(event)
