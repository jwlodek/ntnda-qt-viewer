# Embedding the viewer

`NTNDAViewerWidget` is a regular `QWidget`, so it can go anywhere a widget
can: a layout, a tab, a dock or a splitter. Your application owns the
`QApplication`; the viewer never creates one.

## Minimal example

```python
import sys

from qtpy.QtWidgets import QApplication

from ntnda_qt_viewer import NTNDAViewerWidget

app = QApplication(sys.argv)
viewer = NTNDAViewerWidget("DEV:XSPD1:", image_suffix="Pva1:Image")
viewer.resize(1000, 800)
viewer.show()
viewer.connect_stream()
sys.exit(app.exec())
```

`viewer.connect_stream()` and `viewer.disconnect_stream()` do the same as the
**Connect** and **Disconnect** buttons, so your application can control
streaming directly.

## In a layout next to other widgets

```python
from qtpy.QtWidgets import QHBoxLayout, QLabel, QWidget

from ntnda_qt_viewer import NTNDAViewerWidget


class BeamlinePanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.addWidget(QLabel("Motor controls go here"))
        self.viewer = NTNDAViewerWidget(
            "DEV:XSPD1:",
            parent=self,
            show_roi_controls=False,
            v_profile_position="right",
        )
        layout.addWidget(self.viewer, stretch=1)
```

## In a dock or tab of a main window

```python
from qtpy.QtCore import Qt
from qtpy.QtGui import QCloseEvent
from qtpy.QtWidgets import QDockWidget, QMainWindow, QTabWidget

from ntnda_qt_viewer import NTNDAViewerWidget


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        tabs = QTabWidget()
        self.camera_a = NTNDAViewerWidget("DEV:CAM1:", colormap="JET")
        self.camera_b = NTNDAViewerWidget("DEV:CAM2:", num_rois=2)
        tabs.addTab(self.camera_a, "Camera 1")
        tabs.addTab(self.camera_b, "Camera 2")
        self.setCentralWidget(tabs)

        dock = QDockWidget("Waveform", self)
        self.waveform = NTNDAViewerWidget(
            "DEV:SCOPE:Trace",
            raw_waveform=True,
            image_shape=(256, 1024),
            num_rois=0,
            show_roi_controls=False,
        )
        dock.setWidget(self.waveform)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)

    def closeEvent(self, event: QCloseEvent) -> None:
        # Child widgets don't get closeEvent when the window closes.
        for viewer in (self.camera_a, self.camera_b, self.waveform):
            viewer.close()
        super().closeEvent(event)
```

## Feeding frames in-process

To display images produced inside your own process, pass a registration
function as `push_frame`. The viewer calls it once with its frame callback,
`viewer.push_frame`, which accepts a `(rows, cols)` or `(rows, cols, 3)`
numpy array, copies it, and is safe to call from any thread. In this mode the
viewer never talks to CA/PVA and ROIs are kept in memory. Frames are only
shown while the viewer is connected.

```python
viewer = NTNDAViewerWidget("", push_frame=camera.subscribe)
viewer.connect_stream()
```

## Driving the camera controls

With `show_camera_controls=True` the viewer shows the
[camera controls](usage.md#camera-controls), which by default follow the
areaDetector cam PVs at `<prefix><cam_suffix>`. Pass `camera_controls` to
choose what backs each control. Each one can be:

- **a callback**, called on the Qt main thread with the new value when the
  user changes the control. Report the camera's state with
  `viewer.set_camera_readbacks(...)`, which is safe to call from any thread.
- **a `CameraPV(setpoint, readback)`**, written and monitored while the
  viewer is connected. Like the image and ROI PVs, the names are suffixes
  appended to the prefix, so changing the prefix moves them too. A plain
  string, or a `CameraPV` without `readback`, uses one PV for both.
- **`None`** (the default for any control you leave out), which hides it. If
  no control is configured, the bar is hidden altogether.

Callbacks and PVs can be mixed freely, and are independent of `push_frame`.

```python
from ntnda_qt_viewer import CameraControls, CameraPV, NTNDAViewerWidget

viewer = NTNDAViewerWidget(
    "BL:CAM:",
    push_frame=camera.subscribe,
    show_camera_controls=True,
    camera_controls=CameraControls(
        exposure_time=camera.set_exposure,  # callback
        image_mode=camera.set_mode,
        image_modes=("Single", "Multiple", "Continuous"),
        num_images="Count",  # BL:CAM:Count for setpoint and readback
        acquire=CameraPV("Start", "Busy"),  # BL:CAM:Start, BL:CAM:Busy
        num_images_counter="Taken",  # readback only
        # trigger_mode left out: the Trigger selector is hidden.
    ),
)
camera.on_state_change(
    lambda state: viewer.set_camera_readbacks(
        exposure_time=state.exposure, image_mode=state.mode
    )
)
```

To start from the standard areaDetector PVs and override a few controls, use
`CameraControls.for_area_detector` with `dataclasses.replace`:

```python
import dataclasses

controls = dataclasses.replace(
    CameraControls.for_area_detector("cam1:"),
    acquire=my_run_control.start_stop,
)
```

PVs use PVAccess, or Channel Access with `use_ca=True`. Readbacks you don't
pass to `set_camera_readbacks` keep their current value, and a PV-backed
readback is overwritten by its next monitor update. The acquire state and
`num_images_counter` are shown at the start of the status bar; a callback
camera should report `num_images_counter=0` when an acquisition starts, as
areaDetector drivers do.

## Reacting to clicks on the image

`viewer.add_click_hook(hook)` calls `hook(x, y)` with the integer pixel
column and row each time the image is left-clicked; (0, 0) is the top-left
pixel. Clicks on ROIs or crosshair lines, outside the image, or before the
first frame are ignored. Remove a hook
with `viewer.remove_click_hook(hook)`.

`viewer.image_shape` gives the `(rows, cols)` of the image being shown, or
`None` before the first frame, so `0 <= x < cols` and `0 <= y < rows`. Color
images report their pixel dimensions without the channel axis. Hooks run on
the Qt main thread, like image updates, so the shape read inside a hook is
that of the clicked image.

```python
def on_click(x: int, y: int) -> None:
    rows, cols = viewer.image_shape
    print(f"clicked pixel ({x}, {y}) of a {cols}x{rows} image")


viewer.add_click_hook(on_click)
```

## Reacting to drags on the image

`viewer.add_drag_hook(hook)` calls `hook(state, x, y, dx, dy)` during a
left-drag on the image. `state` is a `DragState`: `START` when the drag
begins, then `MOVE` as the mouse moves, then `FINISH` once when the button is
released. `x` and `y` are the integer pixel column and row where the drag
started, and `dx` and `dy` the whole-pixel offset of the mouse from there
(positive right and down). The offset can point outside the image if the
mouse leaves it.

While any drag hook is registered, left-drags that start on the image go to
the hooks instead of panning it. Drags that start off the image (when zoomed
out), on ROIs or on crosshair lines behave as usual, and scroll-wheel zoom
and double-click reset still work. Remove a hook with
`viewer.remove_drag_hook(hook)`; left-drag pans again once none remain.

```python
from ntnda_qt_viewer import DragState


def on_drag(state: DragState, x: int, y: int, dx: int, dy: int) -> None:
    if state is DragState.FINISH:
        print(f"dragged from ({x}, {y}) to ({x + dx}, {y + dy})")


viewer.add_drag_hook(on_drag)
```

## Getting the image

`viewer.current_image` is the frame being shown, as received: `(rows, cols)`
or `(rows, cols, 3)` in its original dtype, before scaling or colormaps, or
`None` before the first frame. It is a read-only NumPy array that shares
memory with the viewer's frame, so reading it costs nothing even for large
images. Writing to it raises `ValueError`; call `.copy()` for an array you can
modify. New frames replace the image rather than overwrite it, so an array you
hold on to keeps its contents. Read it from the Qt main thread, for example
inside a click or drag hook:

```python
def on_click(x: int, y: int) -> None:
    image = viewer.current_image
    print(f"value at ({x}, {y}): {image[y, x]}")
```

## Drawing over the image

`viewer.image_view_box` is the pyqtgraph `ViewBox` the image is drawn in.
Items added to it use image pixel coordinates, the same ones click and drag
hooks receive: (0, 0) is the top-left pixel, x runs along columns and y along
rows, and pixel `(x, y)` covers `x..x+1` and `y..y+1`. Add overlays with
`ignoreBounds=True` so that double-click reset still zooms to the image. For
example, a rectangle that previews a drag:

```python
import pyqtgraph as pg
from qtpy.QtCore import QRectF

from ntnda_qt_viewer import DragState

preview = pg.QtWidgets.QGraphicsRectItem()
preview.setPen(pg.mkPen("m", width=2))
preview.hide()
viewer.image_view_box.addItem(preview, ignoreBounds=True)


def on_drag(state: DragState, x: int, y: int, dx: int, dy: int) -> None:
    preview.setRect(QRectF(x, y, dx, dy).normalized())
    preview.setVisible(state is not DragState.FINISH)


viewer.add_drag_hook(on_drag)
```

## Custom colors

Pass a `ViewerColors` to restyle the plots, for example to match a light
application theme. Unset fields keep their defaults. The `roi` colors apply
to the first ROIs in order; any further ROIs get generated colors with hues
distinct from those already in use, and each ROI always gets the same color:

```python
from ntnda_qt_viewer import NTNDAViewerWidget, ViewerColors

viewer = NTNDAViewerWidget(
    "DEV:XSPD1:",
    colors=ViewerColors(
        background="white",
        axes="#333333",
        profile_curves="#1f77b4",
        profile_lines="#d62728",
        roi=["#2ca02c", "#9467bd"],
    ),
)
```

Change them later with `viewer.set_colors(...)`; `viewer.colors` returns the
current ones, so `dataclasses.replace(viewer.colors, background="#202020")`
changes a single color. Users can also edit them from **Settings → Colors...**.

## Things to know when embedding

- **Connect and disconnect from code.** `connect_stream()` subscribes using
  the prefix in the prefix field and does nothing if it is empty;
  `disconnect_stream()` is safe to call when not connected.
- **Shut down cleanly.** Closing the viewer stops its image and camera PV
  monitors and closes its ROI PV context. Qt only sends `closeEvent` to
  top-level windows, so call `viewer.close()` from your own window's
  `closeEvent` as above.
- **Sizing.** `auto_resize_on_first_image` is off by default, which suits
  embedding: the viewer fills whatever space the layout gives it. Turn it on
  only for stand-alone windows.
- **No global pyqtgraph settings.** The viewer configures its own plots and
  does not call `pyqtgraph.setConfigOptions`, so it won't change other
  pyqtgraph widgets in your application.
- **OpenGL is off by default.** `use_opengl=True` can stop popup menus from
  painting on some Linux setups; leave it off unless you need it.
- **Hide what you don't need.** `show_roi_controls=False` and `num_rois=0`
  give a plain image and profile viewer; `show_profile_lines=False` (the
  default) hides the crosshair.
- **Invalid options raise `ValueError`** at construction, for example
  `image_shape` without `raw_waveform=True`, or only one of `scale_min` and
  `scale_max`.

## Constructor options

| Argument | Default | Description |
| --- | --- | --- |
| `prefix` | required | PV prefix, or the full array PV with `raw_waveform=True`. |
| `image_suffix` | `"Pva1:Image"` | Suffix of the NTNDArray image PV, `<prefix><image_suffix>`. |
| `auto_resize_on_first_image` | `False` | Resize to fit the first frame. |
| `parent` | `None` | Qt parent widget. |
| `colormap` | `None` | `"Grayscale"` or `"JET"`; `None` means Grayscale. |
| `show_profile_lines` | `False` | Show the crosshair lines. |
| `show_roi_controls` | `True` | Show the ROI controls bar. |
| `v_profile_position` | `"left"` | `"left"` or `"right"`. |
| `h_profile_position` | `"bottom"` | `"top"` or `"bottom"`. |
| `preserve_aspect_ratio` | `False` | Keep square pixels on resize, filling leftover space with the background color. |
| `colors` | `None` | `ViewerColors` for the background, profile plots, profile lines and ROIs; `None` uses the defaults. |
| `use_opengl` | `False` | Use an OpenGL viewport for the plots. |
| `raw_waveform` | `False` | Treat the PV as a flat array. |
| `image_shape` | `None` | `(rows, cols)` for raw waveforms. |
| `color` | `False` | Raw waveform is interleaved RGB. |
| `use_ca` | `False` | Use Channel Access for every PV: the raw waveform, ROIs and camera controls. |
| `num_rois` | `4` | Number of ROIs. |
| `roi_suffix_pattern` | `"ROI{}:"` | Format string for ROI suffixes. |
| `scale_min`, `scale_max` | `None` | Start in manual scaling over this range. |
| `log_scale` | `False` | Start with log scaling. |
| `auto_scale_method` | `"percentile"` | `"percentile"`, `"sigma"` or `"minmax"`. |
| `auto_scale_percentiles` | `(0.1, 99.9)` | Clip percentiles for percentile scaling. |
| `auto_scale_n_sigma` | `3.0` | N for sigma scaling. |
| `push_frame` | `None` | Hook registration function; enables callback mode (no PVs). |
| `show_camera_controls` | `False` | Show the camera controls bar. |
| `cam_suffix` | `"cam1:"` | areaDetector cam plugin suffix used when `camera_controls` is `None`. |
| `camera_controls` | `None` | `CameraControls` choosing a callback, PVs or nothing for each camera control; `None` uses the areaDetector cam PVs. |

Arguments after `parent` are keyword-only. See the
[API reference](api/ntnda_qt_viewer.md#ntndaviewerwidget) for full descriptions.
