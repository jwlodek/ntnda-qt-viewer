# ntnda_qt_viewer
Lightweight Qt live image viewer for EPICS NTNDArray PVs (and plain waveform PVs).

Built on pyqtgraph and p4p.

Author: Jakub Wlodek

## Classes
Classe | Description
--- | ---
[CameraCallbacks](#CameraCallbacks) | Setpoint callbacks that drive the camera controls instead of cam PVs.
[NTNDAProvider](#NTNDAProvider) | Subscribes to an image PV and emits frames as numpy arrays.
[NTNDAViewerWidget](#NTNDAViewerWidget) | Live image viewer for EPICS NTNDArray (or flat waveform) PVs.
[ViewerColors](#ViewerColors) | Colors of the viewer's plot elements.

## CameraCallbacks
```Python
class CameraCallbacks(object)
```
Setpoint callbacks that drive the camera controls instead of cam PVs.

Each callback runs on the Qt main thread when the user changes the
matching control; a control without a callback is disabled. Report the
camera's actual state back with
:meth:`NTNDAViewerWidget.set_camera_readbacks`, including
``num_images_counter=0`` when a new acquisition starts.

### Attributes
Attribute | Type | Optional | Default | Description
--- | --- | --- | --- | ---
set_exposure_time | callable or None | True | None | Called with the requested exposure time in seconds (``float``).
set_image_mode | callable or None | True | None | Called with the requested image mode, one of ``image_modes``.
set_trigger_mode | callable or None | True | None | Called with the requested trigger mode, one of ``trigger_modes``.
set_num_images | callable or None | True | None | Called with the requested number of images (``int``).
set_acquire | callable or None | True | None | Called with ``True`` to start acquiring and ``False`` to stop.
image_modes | sequence of str | True | None | Image modes offered in the selector. The areaDetector modes Single, Multiple and Continuous unless given.
trigger_modes | sequence of str | True | None | Trigger modes offered in the selector. Internal and External, as in the areaDetector base driver, unless given.

### Raises
Error | Description
--- | ---
ValueError | If ``image_modes`` or ``trigger_modes`` is empty.

### Methods
Method | Description
--- | ---
[callback_for](#callback_for) | Return the setpoint callback for a camera control key.
[choices](#choices) | Options for each enum control, keyed like the readbacks.
[__init__](#__init__) | Description for __init__()

### callback_for
```Python
def callback_for(self, key: 'str') -> 'Callable[[object], object] | None'
```
Return the setpoint callback for a camera control key.

### choices
```Python
def choices(self) -> 'dict[str, tuple[str, ...]]'
```
Options for each enum control, keyed like the readbacks.

### __init__
```Python
def __init__(self, set_exposure_time: 'Callable[[float], object] | None' = None, set_image_mode: 'Callable[[str], object] | None' = None, set_trigger_mode: 'Callable[[str], object] | None' = None, set_num_images: 'Callable[[int], object] | None' = None, set_acquire: 'Callable[[bool], object] | None' = None, image_modes: 'tuple[str, ...]' = ('Single', 'Multiple', 'Continuous'), trigger_modes: 'tuple[str, ...]' = ('Internal', 'External')) -> None
```
Description for __init__()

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
[__init__](#__init__) | Description for __init__()
[start](#start) | Start monitoring the NTNDArray PV.
[stop](#stop) | Stop monitoring and clean up.

### __init__
```Python
def __init__(self, channel_name: 'str' = 'DEV:XSPD1:Pva1:Image', *, raw_waveform: 'bool' = False, image_shape: 'tuple[int, int] | None' = None, color: 'bool' = False, use_ca: 'bool' = False) -> 'None'
```
Description for __init__()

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
pva_suffix | str | True | None | PVA plugin suffix; the image PV is ``<prefix><pva_suffix>Image``. Ignored when ``raw_waveform=True``. Default ``"Pva1:"``.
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
use_ca | bool | True | None | Connect over Channel Access instead of PVAccess. Only valid with ``raw_waveform=True``. Default ``False``.
num_rois | int | True | None | Number of ROIs. Default ``4``.
roi_suffix_pattern | str | True | None | Format string producing ROI suffixes for ``1..num_rois``. Default ``"ROI{}:"``.
scale_min | float or None | True | None | Start in manual scaling over this range. Must be passed together.
scale_max | float or None | True | None | Start in manual scaling over this range. Must be passed together.
log_scale | bool | True | None | Start with log intensity scaling. Default ``False``.
auto_scale_method | {"percentile", "sigma", "minmax"} | True | None | How levels are chosen in auto scaling. Default ``"percentile"``.
auto_scale_percentiles | tuple of float | True | None | Low and high clip percentiles for ``"percentile"``. Default ``(0.1, 99.9)``.
auto_scale_n_sigma | float | True | None | N for ``"sigma"``: median +/- N robust standard deviations. Default ``3.0``.
push_frame | callable or None | True | None | Registration function called once with :meth:`push_frame`, e.g. ``camera.subscribe``. When given (callback mode) the viewer never talks to CA/PVA: frames come only from the hook and ROIs are kept in memory. Default ``None`` reads frames and ROIs from PVs.
show_camera_controls | bool | True | None | Show the camera controls bar (exposure time, image mode, trigger mode, number of images and an Acquire/Stop toggle) under the top row; the acquire state and images acquired appear in the status bar. Default ``False``.
cam_suffix | str | True | None | areaDetector cam plugin suffix. Unless ``camera_callbacks`` is given, the camera controls write and monitor the PVs ``<prefix><cam_suffix>{AcquireTime,ImageMode,TriggerMode,NumImages,Acquire}`` and their ``_RBV`` readbacks, plus ``NumImagesCounter_RBV``, over PVAccess while connected. Default ``"cam1:"``.
camera_callbacks | CameraCallbacks or None | True | None | Setpoint callbacks for the camera controls, independent of ``push_frame``. When given the camera controls never talk to PVs; report readbacks with :meth:`set_camera_readbacks`. Default ``None`` uses the cam PVs.

### Raises
Error | Description
--- | ---
ValueError | If an option is out of range or options are combined invalidly.

### Methods
Method | Description
--- | ---
[__init__](#__init__) | Description for __init__()
[set_colors](#set_colors) | Recolor the background, profile plots, profile lines and ROIs.
[connect_stream](#connect_stream) | Subscribe to the image PV and start updating the display.
[disconnect_stream](#disconnect_stream) | Unsubscribe from the image PV and stop updating the display.
[set_camera_controls_visible](#set_camera_controls_visible) | Show or hide the camera controls bar.
[set_camera_readbacks](#set_camera_readbacks) | Update the camera controls' readbacks from outside.
[push_frame](#push_frame) | Display ``image`` directly, bypassing CA and PVA.
[add_click_hook](#add_click_hook) | Call ``hook(x, y)`` whenever the image is left-clicked.
[remove_click_hook](#remove_click_hook) | Remove a hook added with :meth:`add_click_hook`.
[closeEvent](#closeEvent) | Stop the image and camera monitors and close the ROI PV context.

### __init__
```Python
def __init__(self, prefix: 'str', pva_suffix: 'str' = 'Pva1:', auto_resize_on_first_image: 'bool' = False, parent: 'QWidget | None' = None, *, colormap: 'str | None' = None, show_profile_lines: 'bool' = False, show_roi_controls: 'bool' = True, v_profile_position: 'str' = 'left', h_profile_position: 'str' = 'bottom', preserve_aspect_ratio: 'bool' = False, colors: 'ViewerColors | None' = None, use_opengl: 'bool' = False, raw_waveform: 'bool' = False, image_shape: 'tuple[int, int] | None' = None, color: 'bool' = False, use_ca: 'bool' = False, num_rois: 'int' = 4, roi_suffix_pattern: 'str' = 'ROI{}:', scale_min: 'float | None' = None, scale_max: 'float | None' = None, log_scale: 'bool' = False, auto_scale_method: 'str' = 'percentile', auto_scale_percentiles: 'tuple[float, float]' = (0.1, 99.9), auto_scale_n_sigma: 'float' = 3.0, push_frame: 'Callable[[Callable[[np.ndarray], None]], object] | None' = None, show_camera_controls: 'bool' = False, cam_suffix: 'str' = 'cam1:', camera_callbacks: 'CameraCallbacks | None' = None) -> 'None'
```
Description for __init__()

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
prefix (or, for NTNDArrays, the PVA suffix) is empty. In callback
mode (``push_frame`` given) only frames from :meth:`push_frame` are
accepted. While connected, visible camera controls follow the cam
PVs (unless ``camera_callbacks`` was given). Equivalent to pressing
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

Meant for use with ``camera_callbacks``, to report the camera's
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
with (0, 0) at the top-left pixel. Clicks outside the image, on ROIs
or crosshair lines, or before the first frame are ignored. Hooks run
on the Qt main thread.

### remove_click_hook
```Python
def remove_click_hook(self, hook: 'Callable[[int, int], object]') -> 'None'
```
Remove a hook added with :meth:`add_click_hook`.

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
[__init__](#__init__) | Description for __init__()

### roi_color
```Python
def roi_color(self, idx: 'int') -> 'str'
```
Return the color for the ROI at zero-based index ``idx``.

### __init__
```Python
def __init__(self, background: 'str' = '#000000', axes: 'str' = '#969696', profile_curves: 'str' = '#00ffff', profile_lines: 'str' = '#ffff00', roi: 'tuple[str, ...]' = ('#00ff66', '#ffcc00', '#00d9ff', '#ff3366')) -> None
```
Description for __init__()
