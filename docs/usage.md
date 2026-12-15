# Usage

## Launching

```bash
ntnda-qt-viewer DEV:XSPD1:                            # image PV DEV:XSPD1:Pva1:Image
ntnda-qt-viewer DEV:XSPD1: --image-suffix Pva2:Image  # image PV DEV:XSPD1:Pva2:Image
```

The prefix is required unless `--sim` is given. The image PV is
`<prefix><image-suffix>`, and ROI PVs are
`<prefix><roi-suffix>{MinX,MinY,SizeX,SizeY}`. Every PV the viewer uses is
built from the prefix, so changing the prefix moves them all.

### Command-line options

| Option | Description |
| --- | --- |
| `prefix` | Top-level PV prefix, or the full array PV with `--raw-waveform`. |
| `--image-suffix` | Suffix of the NTNDArray image PV (default `Pva1:Image`). |
| `--num-rois N` | Number of ROIs (default 4). |
| `--roi-suffix-pattern` | Format string for ROI suffixes, given 1..N (default `ROI{}:`). |
| `--raw-waveform` | The PV is a flat array, not an NTNDArray. Requires `--image-shape`. |
| `--image-shape ROWS COLS` | Image size used to reshape a raw waveform. |
| `--color` | The raw waveform is interleaved RGB. |
| `--ca` | Use Channel Access instead of PVAccess for all PVs (array, ROIs, camera). Requires `--raw-waveform`. |
| `--scale MIN MAX` | Start in manual scaling over this range. |
| `--log-scale` | Start with log intensity scaling. |
| `--preserve-aspect-ratio` | Keep square pixels when the window is resized (default off). |
| `--auto-scale {percentile,sigma,minmax}` | Auto scaling method (default `percentile`). |
| `--percentiles LOW HIGH` | Clip percentiles for percentile auto scaling (default `0.1 99.9`). |
| `--n-sigma N` | N for sigma auto scaling: median ± N robust sigma (default 3.0). |
| `--log-level {DEBUG,INFO,WARNING,ERROR,CRITICAL}` | Logging verbosity, case-insensitive (default `WARNING`). |
| `--sim {gradient,noise,spot,checkerboard,rings}` | Show a simulated pattern instead of reading PVs. |
| `--camera-controls` | Show the [camera controls](#camera-controls) bar. |
| `--cam-suffix` | areaDetector cam plugin suffix for the camera controls (default `cam1:`). |

### Plain waveform PVs

For a PV that holds a flat array rather than an NTNDArray, pass the full PV
name and the image size:

```bash
ntnda-qt-viewer DEV:CAM:ArrayData --raw-waveform --image-shape 480 640
ntnda-qt-viewer DEV:CAM:ArrayData --raw-waveform --image-shape 480 640 --color
```

ROI PVs are still built as `<prefix><roi-suffix>...`.

### Channel Access

Add `--ca` to use Channel Access instead of PVAccess for every PV the viewer
touches: the plain waveform (for example the `ArrayData` PV of an
areaDetector NDStdArrays plugin), the ROI PVs and the camera control PVs.
`--ca` only works with `--raw-waveform`; NTNDArrays are PVAccess only.

```bash
ntnda-qt-viewer DEV:XSPD1:image1:ArrayData --ca --raw-waveform --image-shape 1024 1024
```

### Simulated images

`--sim` feeds a generated pattern at 20 FPS without any IOC, which is handy
for trying out the viewer or its settings. It connects automatically. The
prefix is optional and only shown in the window. `--image-shape` and
`--color` set the frame format (default 480x640 mono). With
`--camera-controls`, the camera controls drive the simulated camera: the
exposure time sets the frame period, and Single and Multiple image modes stop
after 1 or **Images** frames.

```bash
ntnda-qt-viewer --sim gradient
ntnda-qt-viewer --sim rings --image-shape 1024 1024 --color
ntnda-qt-viewer --sim spot --camera-controls
```

## The window

![Annotated main window](images/main_window.png)

1. **Connection indicator**: when reading PVs, green while frames are
   arriving and red when disconnected. When frames are pushed in-process
   (see [embedding](embedding.md#feeding-frames-in-process)), it simply
   shows whether the viewer is connected.
2. **Prefix** (or **PV** in raw waveform mode): editable while disconnected.
3. **Settings** menu; see [Settings menu](#settings-menu).
4. **Connect / Disconnect**: subscribe to or unsubscribe from the image PV.
   The prefix, image suffix and ROI management are locked while connected.
   These control the image stream only; camera acquisition is started and
   stopped from the [camera controls](#camera-controls).
5. **Image view** with the crosshair (profile) lines and ROI overlays.
6. **Vertical profile**: pixel values along the vertical crosshair line.
7. **Horizontal profile**: pixel values along the horizontal crosshair line.
8. **ROI controls**: a **Set** button and **Enable** checkbox per ROI.
9. **Status bar**: the camera's acquire state and image count (once known),
   framerate, image shape and dtype, and the pixel position and value under
   the cursor.

For color images the profiles show the mean of the R, G and B channels.

## Mouse controls on the image

| Action | Effect |
| --- | --- |
| Scroll wheel | Zoom in and out. |
| Left-drag on the image | Pan. |
| Right-drag | Zoom to the dragged rectangle (or set an ROI in Set mode). |
| Double-click | Reset the zoom to the full image. |
| Drag a yellow crosshair line | Move the profile position. Lines snap to pixel edges and profile the pixel row or column just above or left of them. |
| Hover | Show the pixel position and value in the status bar. |

The profile plots stay aligned with the image when you zoom or pan.

## ROIs

Each ROI maps to an areaDetector ROI plugin at `<prefix><roi-suffix>`.

- **Enable** reads `MinX`, `MinY`, `SizeX` and `SizeY` from the IOC and shows
  the ROI. It needs at least one image frame, and refuses ROIs that are empty
  or outside the image.
- **Set** enters Set mode for that ROI: right-drag a rectangle on the image
  and the ROI is written to the IOC and shown. Set mode then exits.
- Dragging an ROI rectangle or its edge handles writes the new position and
  size back to the IOC.
- **Show ROI Labels** in the settings menu labels each rectangle.

![ROI management dialog](images/roi_management_dialog.png)

**Settings → ROI Management...** lets you rename ROI suffixes, add ROIs (the
IOC must answer for the new suffix) or remove them. At least one ROI must
remain.

## Camera controls

**Settings → Show Camera Controls** (or `--camera-controls`) adds a bar
under the top row for the areaDetector cam plugin at
`<prefix><cam-suffix>` (default `cam1:`):

| Control | Setpoint PV | Readback PV |
| --- | --- | --- |
| Exposure (s) | `AcquireTime` | `AcquireTime_RBV` |
| Mode | `ImageMode` | `ImageMode_RBV` |
| Trigger | `TriggerMode` | `TriggerMode_RBV` |
| Images | `NumImages` | `NumImages_RBV` |
| Acquire / Stop | `Acquire` | `Acquire_RBV` |

Each input shows its readback whenever you aren't editing it, and hovering
over it shows the readback too; inputs are blank (—) until a readback
arrives. Type a value and press Enter (or move focus away) to write it. If
the readback doesn't change within a second, for example because the IOC
rejected the value, the input goes back to showing the readback. The mode
and trigger lists come from the IOC. **Acquire** starts acquisition and
becomes **Stop** while the camera is acquiring. The start of the status bar
shows the acquire state and the number of images acquired so far
(`NumImagesCounter_RBV`), for example `Acquiring | 37 images | 20.0 FPS | ...`.

The cam PVs are read over PVAccess (so the IOC needs QSRV), or Channel Access
with `--ca`, and only while the viewer is connected and the bar is shown;
otherwise the controls are disabled. When embedding, each control can
instead be backed by other PVs or by a callback; see
[Driving the camera controls](embedding.md#driving-the-camera-controls). The bar fits on one line down to a window about 620 px wide and
wraps onto more lines below that.

## Settings menu

![Settings menu](images/settings_menu.png)

| Item | Description |
| --- | --- |
| Scaling... | Opens the scaling dialog (below). |
| Image Suffix... | Changes the image PV suffix. Hidden in raw waveform mode. |
| Max Framerate... | Caps the display refresh rate (1–240 FPS, default 30). |
| ROI Management... | Opens the ROI management dialog. |
| Show Profile Lines | Shows or hides the crosshair lines. |
| Show ROI Labels | Shows or hides ROI name labels. |
| Show ROI Controls | Shows or hides the ROI controls bar. |
| Show Camera Controls | Shows or hides the [camera controls](#camera-controls) bar. |
| Preserve Aspect Ratio | Keeps the image's true aspect ratio on resize, filling leftover space with the background color. |
| Vertical Profile Position | Left or Right of the image. |
| Horizontal Profile Position | Top or Bottom of the image. |
| Colormap | Grayscale or JET. Ignored for color images. |
| Colors... | Opens the colors dialog (below). |

### Scaling

![Scaling dialog](images/scaling_dialog.png)

- **Auto scale** recomputes levels for every frame:
  - **Percentile** clips at the low and high percentiles, so a few hot
    pixels don't wash out the image.
  - **Robust n-sigma (median/MAD)** uses the median ± **N Sigma** robust
    standard deviations.
  - **Min/Max** uses the full frame range.
- **Manual scale** uses fixed **Manual Min** and **Manual Max** values.
- **Log scale** applies `log(1 + value)` before scaling, in either mode.

Changes preview live; **Cancel** restores the previous settings.

### Colors

The **Colors...** dialog sets the color of the plot background, the profile
plot axes and curves, the profile (crosshair) lines and each ROI. Click a
swatch to pick a color. Hovered ROI outlines use a lighter shade of the ROI's
color. By default ROI1–ROI4 are green, yellow, cyan and pink, and any further
ROIs get their own distinct colors, the same on every launch.
**Restore Defaults** resets every swatch; changes apply on **OK**.
When embedding, pass the same colors at startup with
[`colors=ViewerColors(...)`](embedding.md#custom-colors).

### Layout and colormap

Profile positions and the colormap can also be set at startup when
embedding. This is the JET colormap with the profiles on the right and top:

![Alternate layout with JET colormap](images/alternate_layout.png)
