"""Interface for ``python -m napari_ntnd``."""

import logging
import sys
from argparse import ArgumentParser
from collections.abc import Callable

import numpy as np
from qtpy.QtWidgets import QApplication

from . import __version__
from ._camera import DEFAULT_CAM_SUFFIX
from ._sim import SIM_PATTERNS, FrameSimulator, SimulatedCamera
from ._widget import NTNDAViewerWidget

__all__ = ["main"]

_SIM_DEFAULT_SHAPE = (480, 640)
_SIM_FPS = 20
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

logger = logging.getLogger(__name__)


def main() -> None:
    parser = ArgumentParser(description="Qt NTNDArray viewer")
    parser.add_argument("-v", "--version", action="version", version=__version__)
    parser.add_argument(
        "prefix",
        nargs="?",
        default="",
        help="Top-level PV prefix, or the full array PV with --raw-waveform "
        "(optional and display-only with --sim; defaults to the pattern name)",
    )
    parser.add_argument(
        "--image-suffix",
        default="Pva1:Image",
        help="Suffix of the NTNDArray image PV, <prefix><image-suffix> "
        "(default: %(default)s)",
    )
    parser.add_argument(
        "--num-rois",
        type=int,
        default=4,
        help="Number of ROIs (default: %(default)s)",
    )
    parser.add_argument(
        "--roi-suffix-pattern",
        default="ROI{}:",
        help="Format string for ROI suffixes, given 1..N (default: %(default)s)",
    )
    parser.add_argument(
        "--raw-waveform",
        action="store_true",
        help="Target is a flat array instead of an NTNDArray; prefix is the full "
        "PV and --image-shape is required",
    )
    parser.add_argument(
        "--image-shape",
        nargs=2,
        type=int,
        metavar=("ROWS", "COLS"),
        help="Image size for --raw-waveform or --sim (--sim default: 480 640)",
    )
    parser.add_argument(
        "--color",
        action="store_true",
        help="Flat array is interleaved RGB (--raw-waveform), or simulate RGB "
        "frames (--sim)",
    )
    parser.add_argument(
        "--ca",
        action="store_true",
        help="Use Channel Access for all PVs: the array, ROI and camera PVs "
        "(--raw-waveform only)",
    )
    parser.add_argument(
        "--scale",
        nargs=2,
        type=float,
        metavar=("MIN", "MAX"),
        help="Start with manual scaling over this range (default: auto)",
    )
    parser.add_argument(
        "--log-scale",
        action="store_true",
        help="Start with log intensity scaling enabled",
    )
    parser.add_argument(
        "--preserve-aspect-ratio",
        action="store_true",
        help="Keep square pixels when the window is resized",
    )
    parser.add_argument(
        "--auto-scale",
        choices=("percentile", "sigma", "minmax"),
        default="percentile",
        help="Auto scaling method (default: %(default)s)",
    )
    parser.add_argument(
        "--percentiles",
        nargs=2,
        type=float,
        default=(0.1, 99.9),
        metavar=("LOW", "HIGH"),
        help="Clip percentiles for --auto-scale percentile (default: 0.1 99.9)",
    )
    parser.add_argument(
        "--n-sigma",
        type=float,
        default=3.0,
        help="N for --auto-scale sigma, median +/- N robust sigma "
        "(default: %(default)s)",
    )
    parser.add_argument(
        "--sim",
        choices=SIM_PATTERNS,
        help="Show a simulated pattern fed in-process instead of reading PVs; "
        "uses --image-shape and --color for the frame format",
    )
    parser.add_argument(
        "--camera-controls",
        action="store_true",
        help="Show camera controls (exposure, image mode, number of images, "
        "acquire); with --sim they drive the simulated camera",
    )
    parser.add_argument(
        "--cam-suffix",
        default=DEFAULT_CAM_SUFFIX,
        help="areaDetector cam plugin suffix used by the camera controls, "
        "giving PVs <prefix><cam-suffix>AcquireTime etc. (default: %(default)s)",
    )
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=_LOG_LEVELS,
        default="WARNING",
        help="Logging verbosity (default: %(default)s)",
    )
    args = parser.parse_args()
    if args.sim:
        if args.raw_waveform or args.ca:
            parser.error("--raw-waveform and --ca cannot be used with --sim")
    elif not args.prefix:
        parser.error("prefix is required unless --sim is given")
    elif args.raw_waveform and args.image_shape is None:
        parser.error("--image-shape is required with --raw-waveform")
    elif not args.raw_waveform and (args.image_shape or args.color or args.ca):
        parser.error("--image-shape, --color and --ca require --raw-waveform")
    if args.scale and args.scale[0] >= args.scale[1]:
        parser.error("--scale MIN must be less than MAX")

    # The package logger only has a NullHandler, so the app must add one.
    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logger.debug("Parsed arguments: %s", vars(args))

    image_shape = tuple(args.image_shape) if args.image_shape else None
    app = QApplication.instance() or QApplication(sys.argv)
    try:
        hook: Callable[[Callable[[np.ndarray], None]], None] | None = None
        camera: SimulatedCamera | None = None
        if args.sim:
            logger.info(
                "Simulating %s pattern at %d FPS",
                args.sim,
                _SIM_FPS,
            )
            simulator = FrameSimulator(
                args.sim, image_shape or _SIM_DEFAULT_SHAPE, args.color
            )
            camera = SimulatedCamera(simulator, exposure_time=1 / _SIM_FPS)
            hook = camera.subscribe
        widget = NTNDAViewerWidget(
            prefix=args.prefix or args.sim or "",
            image_suffix=args.image_suffix,
            num_rois=args.num_rois,
            roi_suffix_pattern=args.roi_suffix_pattern,
            auto_resize_on_first_image=True,
            raw_waveform=args.raw_waveform,
            image_shape=None if args.sim else image_shape,
            color=args.color and not args.sim,
            scale_min=args.scale[0] if args.scale else None,
            scale_max=args.scale[1] if args.scale else None,
            use_ca=args.ca,
            log_scale=args.log_scale,
            preserve_aspect_ratio=args.preserve_aspect_ratio,
            auto_scale_method=args.auto_scale,
            auto_scale_percentiles=tuple(args.percentiles),
            auto_scale_n_sigma=args.n_sigma,
            push_frame=hook,
            show_camera_controls=args.camera_controls,
            cam_suffix=args.cam_suffix,
            camera_controls=camera.camera_controls() if camera else None,
        )
    except ValueError as exc:
        parser.error(str(exc))
    widget.resize(1024, 768)
    widget.show()
    if camera is not None:
        camera.subscribe_readbacks(widget.set_camera_readbacks)
        widget.connect_stream()
        camera.set_acquire(True)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
