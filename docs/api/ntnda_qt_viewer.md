# ntnda_qt_viewer
Lightweight Qt live image viewer for EPICS NTNDArray PVs (and plain waveform PVs).

Built on pyqtgraph and p4p.

Author: Jakub Wlodek

## Classes
Classe | Description
--- | ---
[CameraControls](#cameracontrols) | Where each camera control gets and sends its values.
[CameraPV](#camerapv) | A setpoint PV and the PV that reads it back.
[DragState](#dragstate) | Stage of a left-drag on the image, passed to drag hooks.
[NTNDAProvider](#ntndaprovider) | Subscribes to an image PV and emits frames as numpy arrays.
[NTNDAViewerWidget](#ntndaviewerwidget) | Live image viewer for EPICS NTNDArray (or flat waveform) PVs.
[ViewerColors](#viewercolors) | Colors of the viewer's plot elements.

## CameraControls
```Python
class CameraControls(object)
```
Where each camera control gets and sends its values.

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

### Attributes
Attribute | Type | Optional | Default | Description
--- | --- | --- | --- | ---
exposure_time | callable, CameraPV, str or None | True | None | Exposure time in seconds; a callback gets a ``float``.
image_mode | callable, CameraPV, str or None | True | None | Image mode; a callback gets one of ``image_modes``.
trigger_mode | callable, CameraPV, str or None | True | None | Trigger mode; a callback gets one of ``trigger_modes``.
num_images | callable, CameraPV, str or None | True | None | Number of images per acquisition; a callback gets an ``int``.
acquire | callable, CameraPV, str or None | True | None | Acquire/Stop toggle; a callback gets ``True`` to start acquiring and ``False`` to stop. Its readback is the acquire state shown in the status bar.
num_images_counter | CameraPV, str or None | True | None | PV counting the images acquired so far, shown in the status bar. Only its readback is used. With ``None``, report the count with :meth:`NTNDAViewerWidget.set_camera_readbacks` instead, resetting it to 0 when an acquisition starts.
image_modes | sequence of str | True | None | Options for a callback-backed image mode. PV-backed enums take their options from the IOC. Single, Multiple and Continuous unless given.
trigger_modes | sequence of str | True | None | Options for a callback-backed trigger mode. Internal and External unless given.

### Raises
Error | Description
--- | ---
ValueError | If ``image_modes`` or ``trigger_modes`` is empty, or ``num_images_counter`` is a callback.

### Methods
Method | Description
--- | ---
[source](#source) | The callback, PVs or ``None`` backing a camera control key.
[pvs](#pvs) | The PV-backed controls, keyed like the readbacks.
[choices](#choices) | Options for each enum control, keyed like the readbacks.

### source
```Python
def source(self, key: 'str') -> 'CameraSource'
```
The callback, PVs or ``None`` backing a camera control key.

### pvs
```Python
def pvs(self) -> 'dict[str, CameraPV]'
```
The PV-backed controls, keyed like the readbacks.

### choices
```Python
def choices(self) -> 'dict[str, tuple[str, ...]]'
```
Options for each enum control, keyed like the readbacks.

## CameraPV
```Python
class CameraPV(object)
```
A setpoint PV and the PV that reads it back.

Both names are suffixes appended to the viewer's prefix, like the image
and ROI PVs, so changing the prefix moves every PV together.

### Attributes
Attribute | Type | Optional | Default | Description
--- | --- | --- | --- | ---
setpoint | str | False | N/A | Suffix of the PV written when the control changes.
readback | str or None | True | setpoint | Suffix of the PV monitored to show the current value. Defaults to ``setpoint``, for PVs that are written and read back directly.

### Methods
Method | Description
--- | ---
[with_prefix](#with_prefix) | The full PV names under ``prefix``.

### with_prefix
```Python
def with_prefix(self, prefix: 'str') -> 'CameraPV'
```
The full PV names under ``prefix``.

## DragState
```Python
class DragState(Enum)
```
Stage of a left-drag on the image, passed to drag hooks.

## NTNDAProvider
```Python
class NTNDAProvider(QObject)
```
Subscribes to an image PV and emits frames as numpy arrays.

The monitor callback runs in a worker thread; frames are forwarded to the
Qt main thread through the ``new_frame`` signal.

### Attributes
Attribute | Type | Optional | Default | Description
--- | --- | --- | --- | ---
channel_name | str | True | None | Full name of the PV to monitor.
raw_waveform | bool | True | None | Treat the PV as a flat array instead of an NTNDArray. Requires ``image_shape``. Default ``False``.
image_shape | tuple of int or None | True | None | ``(rows, cols)`` used to reshape flat arrays.
color | bool | True | None | Flat arrays are interleaved RGB. Default ``False``.
use_ca | bool | True | None | Monitor over Channel Access instead of PVAccess. Only valid with ``raw_waveform=True``. Default ``False``.

### Raises
Error | Description
--- | ---
ValueError | If ``raw_waveform`` is set without ``image_shape``, or ``use_ca`` is set without ``raw_waveform``.

### Methods
Method | Description
--- | ---
[start](#start) | Start monitoring the NTNDArray PV.
[stop](#stop) | Stop monitoring and clean up.

### start
```Python
def start(self) -> 'None'
```
Start monitoring the NTNDArray PV.

### stop
```Python
def stop(self) -> 'None'
```
Stop monitoring and clean up.

## NTNDAViewerWidget
```Python
class NTNDAViewerWidget(QWidget)
```
Live image viewer for EPICS NTNDArray (or flat waveform) PVs.

Shows the image with draggable crosshair lines, linked horizontal and
vertical pixel profile plots, ROI overlays backed by areaDetector ROI
plugin PVs, and a settings menu for scaling, colormap and layout.

### Attributes
Attribute | Type | Optional | Default | Description
--- | --- | --- | --- | ---
prefix | str | False | N/A | Top-level PV prefix, e.g. ``"DEV:XSPD1:"``. With ``raw_waveform=True`` this is the full array PV name. ROI PVs are always ``<prefix><roi suffix>{MinX,MinY,SizeX,SizeY}``.
image_suffix | str | True | None | Suffix of the NTNDArray image PV, which is ``<prefix><image_suffix>``. Ignored when ``raw_waveform=True``. Default ``"Pva1:Image"``.
auto_resize_on_first_image | bool | True | None | Resize the widget to fit the first received frame. Useful for stand-alone windows, usually off when embedded. Default ``False``.
parent | QWidget or None | True | None | Qt parent widget.
colormap | {"Grayscale", "JET"} or None | True | None | Initial colormap for mono images. ``None`` means Grayscale. Ignored (with a logged warning if set) for color images.
show_profile_lines | bool | True | None | Show the crosshair lines on the image. Default ``False``.
show_roi_controls | bool | True | None | Show the ROI controls bar under the image. Default ``True``.
v_profile_position | {"left", "right"} | True | None | Side of the image for the vertical profile plot. Default ``"left"``.
h_profile_position | {"top", "bottom"} | True | None | Side of the image for the horizontal profile plot. Default ``"bottom"``.
preserve_aspect_ratio | bool | True | None | Keep square image pixels on resize, filling leftover space with the background color. The profile plots stay attached to the image edges. Default ``False``.
colors | ViewerColors or None | True | None | Colors of the background, profile plots, profile lines and ROIs. ``None`` uses the :class:`ViewerColors` defaults. Can be changed later with :meth:`set_colors` or from the Settings menu.
use_opengl | bool | True | None | Render the plots with an OpenGL viewport. On some Linux setups this stops popup menus from painting. Default ``False``.
raw_waveform | bool | True | None | Treat the PV as a flat array instead of an NTNDArray. Requires ``image_shape``. Default ``False``.
image_shape | tuple of int or None | True | None | ``(rows, cols)`` used to reshape the flat array. Only valid with ``raw_waveform=True``.
color | bool | True | None | The flat array is interleaved RGB. Only valid with ``raw_waveform=True``. Default ``False``.
use_ca | bool | True | None | Use Channel Access instead of PVAccess for every PV: the image, the ROI PVs and the camera control PVs. Only valid with ``raw_waveform=True``, since NTNDArrays are PVAccess only. Default ``False``.
num_rois | int | True | None | Number of ROIs. Default ``4``.
roi_suffix_pattern | str | True | None | Format string producing ROI suffixes for ``1..num_rois``. Default ``"ROI{}:"``.
scale_min | float or None | True | None | Start in manual scaling over this range. Must be passed together.
scale_max | float or None | True | None | Start in manual scaling over this range. Must be passed together.
log_scale | bool | True | None | Start with log intensity scaling. Default ``False``.
auto_scale_method | {"percentile", "sigma", "minmax"} | True | None | How levels are chosen in auto scaling. Default ``"percentile"``.
auto_scale_percentiles | tuple of float | True | None | Low and high clip percentiles for ``"percentile"``. Default ``(0.1, 99.9)``.
auto_scale_n_sigma | float | True | None | N for ``"sigma"``: median +/- N robust standard deviations. Default ``3.0``.
push_frame | callable or None | True | None | Registration function called once with :meth:`push_frame`, e.g. ``camera.subscribe``. When given (callback mode) the viewer never talks to CA/PVA: frames come only from the hook, ROIs are kept in memory, and the connection indicator shows whether the viewer is connected. Default ``None`` reads frames and ROIs from PVs.
show_camera_controls | bool | True | None | Show the camera controls bar (exposure time, image mode, trigger mode, number of images and an Acquire/Stop toggle) under the top row; the acquire state and images acquired appear in the status bar. Controls not configured in ``camera_controls`` are hidden. Default ``False``.
cam_suffix | str | True | None | areaDetector cam plugin suffix used when ``camera_controls`` is ``None``: the controls then use ``CameraControls.for_area_detector(cam_suffix)``, i.e. the ``<prefix><cam_suffix>`` ``AcquireTime``, ``ImageMode``, ``TriggerMode``, ``NumImages`` and ``Acquire`` PVs with their ``_RBV`` readbacks and ``NumImagesCounter_RBV``. Default ``"cam1:"``.
camera_controls | CameraControls or None | True | None | What backs each camera control: setpoint callbacks, PVs or nothing, mixed freely and independent of ``push_frame``. PV names are suffixes appended to the prefix, and are followed while the viewer is connected; callback-backed controls report readbacks with :meth:`set_camera_readbacks`. Default ``None`` uses the areaDetector cam PVs (see ``cam_suffix``).

### Raises
Error | Description
--- | ---
ValueError | If an option is out of range or options are combined invalidly.

### Methods
Method | Description
--- | ---
[set_colors](#set_colors) | Recolor the background, profile plots, profile lines and ROIs.
[connect_stream](#connect_stream) | Subscribe to the image PV and start updating the display.
[disconnect_stream](#disconnect_stream) | Unsubscribe from the image PV and stop updating the display.
[set_camera_controls_visible](#set_camera_controls_visible) | Show or hide the camera controls bar.
[set_camera_readbacks](#set_camera_readbacks) | Update the camera controls' readbacks from outside.
[push_frame](#push_frame) | Display ``image`` directly, bypassing CA and PVA.
[add_click_hook](#add_click_hook) | Call ``hook(x, y)`` whenever the image is left-clicked.
[remove_click_hook](#remove_click_hook) | Remove a hook added with :meth:`add_click_hook`.
[add_drag_hook](#add_drag_hook) | Call ``hook(state, x, y, dx, dy)`` while the image is left-dragged.
[remove_drag_hook](#remove_drag_hook) | Remove a hook added with :meth:`add_drag_hook`.
[closeEvent](#closeevent) | Stop the image and camera monitors and close the ROI PV context.

### set_colors
```Python
def set_colors(self, colors: 'ViewerColors') -> 'None'
```
Recolor the background, profile plots, profile lines and ROIs.

#### Parameters
Parameter | Type | Optional | Default | Description
--- | --- | --- | --- | ---
colors | ViewerColors | False | N/A | The new colors. Equivalent to accepting the **Colors...** dialog.

### connect_stream
```Python
def connect_stream(self) -> 'None'
```
Subscribe to the image PV and start updating the display.

Uses the prefix currently in the prefix field. Does nothing if the
prefix (or, for NTNDArrays, the image suffix) is empty. In callback
mode (``push_frame`` given) only frames from :meth:`push_frame` are
accepted. While connected, visible camera controls follow the cam
PVs they're backed by. Equivalent to pressing
**Connect**.

### disconnect_stream
```Python
def disconnect_stream(self) -> 'None'
```
Unsubscribe from the image PV and stop updating the display.

Also stops following the cam PVs. Safe to call when not connected.
Equivalent to pressing **Disconnect**.

### set_camera_controls_visible
```Python
def set_camera_controls_visible(self, visible: 'bool') -> 'None'
```
Show or hide the camera controls bar.

Equivalent to toggling **Show Camera Controls** in the Settings menu.
Hidden controls stop following the cam PVs.

### set_camera_readbacks
```Python
def set_camera_readbacks(self, *, exposure_time: 'float | None' = None, image_mode: 'str | None' = None, trigger_mode: 'str | None' = None, num_images: 'int | None' = None, num_images_counter: 'int | None' = None, acquiring: 'bool | None' = None) -> 'None'
```
Update the camera controls' readbacks from outside.

Meant for callback-backed ``camera_controls``, to report the camera's
actual state after a setpoint callback or any other change. Safe to
call from any thread. Arguments left as ``None`` keep their current
readback.

#### Parameters
Parameter | Type | Optional | Default | Description
--- | --- | --- | --- | ---
exposure_time | float or None | True | None | Exposure time in seconds.
image_mode | str or None | True | None | Current image mode, e.g. ``"Continuous"``.
trigger_mode | str or None | True | None | Current trigger mode, e.g. ``"Internal"``.
num_images | int or None | True | None | Number of images per acquisition.
num_images_counter | int or None | True | None | Images acquired so far in the current acquisition, shown in the status bar. Report ``0`` when a new acquisition starts, as areaDetector drivers do.
acquiring | bool or None | True | None | Whether the camera is acquiring; switches the Acquire/Stop toggle.

### push_frame
```Python
def push_frame(self, image: 'np.ndarray') -> 'None'
```
Display ``image`` directly, bypassing CA and PVA.

Intended to be registered as a hook/callback with an in-process data
source. Safe to call from any thread; the frame is copied and shown
on the Qt main thread, subject to the max framerate. Frames are
dropped while the viewer is stopped.

#### Parameters
Parameter | Type | Optional | Default | Description
--- | --- | --- | --- | ---
image | numpy.ndarray | False | N/A | ``(rows, cols)`` mono or ``(rows, cols, 3)`` RGB image.

#### Raises
Error | Description
--- | ---
ValueError | If ``image`` does not have a supported shape.

### add_click_hook
```Python
def add_click_hook(self, hook: 'Callable[[int, int], object]') -> 'None'
```
Call ``hook(x, y)`` whenever the image is left-clicked.

``x`` and ``y`` are the integer pixel column and row of the click,
with (0, 0) at the top-left pixel; :attr:`image_shape` gives the
image size. Clicks outside the image, on ROIs or crosshair lines, or
before the first frame are ignored. Hooks run on the Qt main thread.

### remove_click_hook
```Python
def remove_click_hook(self, hook: 'Callable[[int, int], object]') -> 'None'
```
Remove a hook added with :meth:`add_click_hook`.

### add_drag_hook
```Python
def add_drag_hook(self, hook: 'Callable[[DragState, int, int, int, int], object]') -> 'None'
```
Call ``hook(state, x, y, dx, dy)`` while the image is left-dragged.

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

### remove_drag_hook
```Python
def remove_drag_hook(self, hook: 'Callable[[DragState, int, int, int, int], object]') -> 'None'
```
Remove a hook added with :meth:`add_drag_hook`.

Left-drag pans the image again once no drag hooks remain.

### closeEvent
```Python
def closeEvent(self, event: 'QCloseEvent') -> 'None'
```
Stop the image and camera monitors and close the ROI PV context.

## ViewerColors
```Python
class ViewerColors(object)
```
Colors of the viewer's plot elements.

Each color is any name :class:`QColor` accepts, such as ``"#1e1e1e"`` or
``"white"``.

### Attributes
Attribute | Type | Optional | Default | Description
--- | --- | --- | --- | ---
background | str | True | None | Background of the image and profile plot area. Default ``"#000000"``.
axes | str | True | None | Profile plot axis lines, ticks, tick labels and titles. Default ``"#969696"``.
profile_curves | str | True | None | Horizontal and vertical profile curves. Default ``"#00ffff"``.
profile_lines | str | True | None | Crosshair (profile) lines drawn on the image. Default ``"#ffff00"``.
roi | sequence of str | True | None | Colors of the first ROIs' outlines and labels, in order. ROIs beyond these get generated colors with hues as far as possible from those already in use; generation is deterministic, so a given ROI always gets the same color. An empty sequence generates every ROI's color. Hovered outlines use a lighter shade. Default green, yellow, cyan and pink.

### Raises
Error | Description
--- | ---
ValueError | If a color name is invalid.

### Methods
Method | Description
--- | ---
[roi_color](#roi_color) | Return the color for the ROI at zero-based index ``idx``.

### roi_color
```Python
def roi_color(self, idx: 'int') -> 'str'
```
Return the color for the ROI at zero-based index ``idx``.
