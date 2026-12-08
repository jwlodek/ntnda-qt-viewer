"""Tests for the camera controls."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock

import numpy as np
import pytest
from pytest_mock import MockerFixture
from qtpy.QtCore import QCoreApplication


def _bar_texts(widget: object) -> dict[str, str]:
    """What the camera inputs show; "" when a readback is unknown."""
    bar = widget._camera_bar  # type: ignore[attr-defined]
    return {
        "exposure": bar._edits["exposure_time"].text(),
        "mode": bar._combos["image_mode"].currentText(),
        "images": bar._edits["num_images"].text(),
        "acquire": bar._acquire_btn.text(),
        "trigger": bar._combos["trigger_mode"].currentText(),
        "acquired": str(widget._camera_image_count),  # type: ignore[attr-defined]
    }


def test_camera_bar_readbacks_and_setpoints(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer._camera import _CameraControlsBar

    single_shot = mocker.patch("ntnda_qt_viewer._camera.QTimer.singleShot")
    bar = _CameraControlsBar(
        {"image_mode": ("Single", "Multiple"), "trigger_mode": ("Internal", "Ext")}
    )
    exposure, num_images = bar._edits["exposure_time"], bar._edits["num_images"]
    requested: list[tuple[str, object]] = []
    bar.setpoint_requested.connect(lambda key, value: requested.append((key, value)))

    bar.update_readbacks(
        {
            "exposure_time": 0.25,
            "image_mode": "Multiple",
            "trigger_mode": "Ext",
            "num_images": 5,
        }
    )
    # Inputs show their readbacks, which are also named in the tooltips.
    assert exposure.text() == "0.25"
    assert exposure.toolTip() == "Readback: 0.25"
    assert bar._combos["image_mode"].currentText() == "Multiple"
    assert bar._combos["trigger_mode"].toolTip() == "Readback: Ext"
    assert num_images.text() == "5"

    # Only user edits are written, and only once.
    exposure.setText("0.5")
    exposure.setModified(True)
    bar.update_readbacks({"exposure_time": 0.3})  # doesn't clobber typing
    assert exposure.text() == "0.5"
    exposure.editingFinished.emit()
    exposure.editingFinished.emit()
    num_images.editingFinished.emit()
    assert requested == [("exposure_time", 0.5)]
    # If the write never changes the readback, the input shows it again.
    single_shot.call_args.args[1]()
    assert exposure.text() == "0.3"

    # Dropdowns follow the readback even while focused.
    bar._combos["trigger_mode"].setFocus()
    bar._combos["trigger_mode"].activated.emit(0)
    bar.update_readbacks({"trigger_mode": "Ext"})
    assert bar._combos["trigger_mode"].currentText() == "Ext"
    bar._acquire_btn.click()
    bar.update_readbacks({"acquiring": True})
    assert bar._acquire_btn.text() == "Stop"
    bar._acquire_btn.click()
    assert requested[1:] == [
        ("trigger_mode", "Internal"),
        ("acquiring", True),
        ("acquiring", False),
    ]

    bar.clear_readbacks()
    assert exposure.text() == ""
    assert exposure.placeholderText() == "—"
    assert bar._combos["image_mode"].currentIndex() == -1
    assert exposure.toolTip() == "Readback: unknown"
    assert bar._acquire_btn.text() == "Acquire"
    with pytest.raises(ValueError, match="num_images_counter"):
        bar.update_readbacks({"num_images_counter": 1})  # shown in the status bar


def test_camera_controls_sources() -> None:
    from ntnda_qt_viewer import CameraControls, CameraPV

    exposure = MagicMock()
    controls = CameraControls(
        exposure_time=exposure,
        acquire=CameraPV("X:Go", "X:Busy"),
        num_images="X:Count",
        image_modes=["A"],  # type: ignore[arg-type]
    )
    assert controls.image_modes == ("A",)
    assert controls.choices()["trigger_mode"] == ("Internal", "External")
    assert controls.source("exposure_time") is exposure
    assert controls.source("image_mode") is None
    # A bare string is one PV for both setpoint and readback.
    assert controls.source("num_images") == CameraPV("X:Count", "X:Count")
    assert controls.pvs() == {
        "num_images": CameraPV("X:Count"),
        "acquiring": CameraPV("X:Go", "X:Busy"),
    }

    area_detector = CameraControls.for_area_detector("cam2:")
    assert area_detector.source("exposure_time") == CameraPV(
        "cam2:AcquireTime", "cam2:AcquireTime_RBV"
    )
    assert area_detector.pvs()["num_images_counter"].readback_pv == (
        "cam2:NumImagesCounter_RBV"
    )
    assert CameraPV("cam1:Acquire", "cam1:Acquire_RBV").with_prefix("D:") == (
        CameraPV("D:cam1:Acquire", "D:cam1:Acquire_RBV")
    )

    with pytest.raises(ValueError, match="image_modes"):
        CameraControls(image_modes=())
    with pytest.raises(ValueError, match="trigger_modes"):
        CameraControls(trigger_modes=[])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="num_images_counter"):
        CameraControls(num_images_counter=lambda: 0)  # type: ignore[arg-type]


@pytest.mark.usefixtures("mock_pg")
def test_widget_camera_callback_mode(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer import CameraControls, NTNDAViewerWidget

    mocker.patch("ntnda_qt_viewer._widget.NTNDAProvider")
    context = mocker.patch("ntnda_qt_viewer._epics.Context")
    set_exposure = MagicMock()
    set_acquire = MagicMock(side_effect=RuntimeError("camera busy"))
    widget = NTNDAViewerWidget(
        "DEV:",
        show_camera_controls=True,
        camera_controls=CameraControls(
            exposure_time=set_exposure,
            acquire=set_acquire,
            image_modes=("Fast", "Slow"),
        ),
    )
    bar = widget._camera_bar
    # Usable without connecting; controls without a callback are disabled.
    assert bar._edits["exposure_time"].isEnabled()
    assert bar._acquire_btn.isEnabled()
    assert not bar._combos["image_mode"].isEnabled()
    assert not bar._combos["trigger_mode"].isEnabled()
    assert not bar._edits["num_images"].isEnabled()
    mode_combo = bar._combos["image_mode"]
    assert [mode_combo.itemText(i) for i in range(2)] == ["Fast", "Slow"]

    bar.setpoint_requested.emit("exposure_time", 0.1)
    set_exposure.assert_called_once_with(0.1)
    bar._acquire_btn.click()  # A failing callback is logged, not raised.
    set_acquire.assert_called_once_with(True)

    thread = threading.Thread(
        target=widget.set_camera_readbacks,
        kwargs={
            "exposure_time": 0.1,
            "image_mode": "Slow",
            "num_images_counter": 4,
            "acquiring": True,
        },
    )
    thread.start()
    thread.join()
    qapp.processEvents()
    assert _bar_texts(widget) == {
        "exposure": "0.1",
        "mode": "Slow",
        "images": "",
        "acquire": "Stop",
        "trigger": "",
        "acquired": "4",
    }

    widget.connect_stream()
    context.assert_not_called()


@pytest.mark.usefixtures("mock_pg")
def test_widget_camera_pv_mode(mocker: MockerFixture, qapp: QCoreApplication) -> None:
    from p4p.client.thread import Disconnected

    from ntnda_qt_viewer import NTNDAViewerWidget

    mocker.patch("ntnda_qt_viewer._widget.NTNDAProvider")
    context_cls = mocker.patch("ntnda_qt_viewer._epics.Context")
    ctxt = context_cls.return_value

    widget = NTNDAViewerWidget("DEV:", cam_suffix="cam2:")
    widget.connect_stream()
    context_cls.assert_not_called()  # hidden controls don't touch PVs

    widget.set_camera_controls_visible(True)
    assert widget._show_camera_controls_action.isChecked()
    context_cls.assert_called_once_with("pva")
    monitors = {c.args[0]: c.args[1] for c in ctxt.monitor.call_args_list}
    assert set(monitors) == {
        "DEV:cam2:AcquireTime_RBV",
        "DEV:cam2:ImageMode_RBV",
        "DEV:cam2:TriggerMode_RBV",
        "DEV:cam2:NumImages_RBV",
        "DEV:cam2:NumImagesCounter_RBV",
        "DEV:cam2:Acquire_RBV",
    }
    assert widget._camera_bar._acquire_btn.isEnabled()

    class FakeEnum(int):
        raw: dict[str, list[str]]

    mode = FakeEnum(2)
    mode.raw = {"value.choices": ["Single", "Multiple", "Continuous", "Burst"]}
    monitors["DEV:cam2:AcquireTime_RBV"](0.5)
    monitors["DEV:cam2:ImageMode_RBV"](mode)
    trigger = FakeEnum(1)
    trigger.raw = {"value.choices": ["Internal", "External", "Software"]}
    monitors["DEV:cam2:TriggerMode_RBV"](trigger)
    monitors["DEV:cam2:NumImages_RBV"](10)
    monitors["DEV:cam2:NumImagesCounter_RBV"](7)
    monitors["DEV:cam2:Acquire_RBV"](FakeEnum(1))
    qapp.processEvents()
    assert _bar_texts(widget) == {
        "exposure": "0.5",
        "mode": "Continuous",
        "images": "10",
        "acquire": "Stop",
        "trigger": "External",
        "acquired": "7",
    }
    # Enum options come from the IOC's choices.
    assert widget._camera_bar._combos["image_mode"].count() == 4
    assert widget._camera_bar._combos["trigger_mode"].count() == 3

    bar = widget._camera_bar
    for key, value in (
        ("exposure_time", 0.2),
        ("image_mode", "Burst"),
        ("trigger_mode", "Software"),
        ("num_images", 3),
        ("acquiring", False),
    ):
        bar.setpoint_requested.emit(key, value)
    puts = [(c.args[0], c.args[1]) for c in ctxt.put.call_args_list]
    assert puts == [
        ("DEV:cam2:AcquireTime", 0.2),
        ("DEV:cam2:ImageMode", 3),
        ("DEV:cam2:TriggerMode", 2),
        ("DEV:cam2:NumImages", 3),
        ("DEV:cam2:Acquire", 0),
    ]
    assert all(c.kwargs == {"wait": False} for c in ctxt.put.call_args_list)

    monitors["DEV:cam2:AcquireTime_RBV"](Disconnected())
    qapp.processEvents()
    assert _bar_texts(widget)["exposure"] == ""

    widget.disconnect_stream()
    ctxt.close.assert_called_once()
    assert _bar_texts(widget)["mode"] == ""
    assert not widget._camera_bar._acquire_btn.isEnabled()


def test_simulated_camera_multiple_mode(qapp: QCoreApplication) -> None:
    from ntnda_qt_viewer._sim import FrameSimulator, SimulatedCamera

    camera = SimulatedCamera(FrameSimulator("noise", (4, 4)))
    frames: list[np.ndarray] = []
    readbacks: list[dict[str, object]] = []
    camera.subscribe(frames.append)
    camera.subscribe_readbacks(lambda **state: readbacks.append(state))

    camera.set_image_mode("Multiple")
    camera.set_num_images(3)
    camera.set_exposure_time(0.2)
    for _ in range(2):  # the counter restarts with each acquisition
        camera.set_acquire(True)
        assert readbacks[-1]["num_images_counter"] == 0
        for _ in range(5):
            if camera.acquiring:
                camera._acquire_frame()
        assert not camera.acquiring
        assert readbacks[-1] == {
            "exposure_time": 0.2,
            "image_mode": "Multiple",
            "trigger_mode": "Internal",
            "num_images": 3,
            "num_images_counter": 3,
            "acquiring": False,
        }
    assert len(frames) == 6


def test_main_camera_controls_args(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer import __main__ as cli

    widget_cls = mocker.patch.object(
        cli, "NTNDAViewerWidget", side_effect=ValueError("stop")
    )
    mocker.patch(
        "sys.argv",
        ["ntnda-qt-viewer", "DEV:", "--camera-controls", "--cam-suffix", "cam2:"],
    )
    with pytest.raises(SystemExit):
        cli.main()
    kwargs = widget_cls.call_args.kwargs
    assert kwargs["show_camera_controls"] is True
    assert kwargs["cam_suffix"] == "cam2:"
    assert kwargs["camera_controls"] is None
    assert kwargs["image_suffix"] == "Pva1:Image"


@pytest.mark.usefixtures("mock_pg")
def test_widget_status_bar_shows_acquire_state(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer import CameraControls, NTNDAViewerWidget

    mocker.patch("ntnda_qt_viewer._widget.NTNDAProvider")
    context_cls = mocker.patch("ntnda_qt_viewer._epics.Context")

    widget = NTNDAViewerWidget("DEV:", camera_controls=CameraControls())
    widget._current_image = np.zeros((2, 3), dtype=np.uint8)
    widget._refresh_status_bar()
    assert widget._status_label.text().startswith("0.0 FPS")  # state unknown

    widget.set_camera_readbacks(acquiring=True)
    qapp.processEvents()
    assert widget._status_label.text().startswith("Acquiring | 0.0 FPS")
    widget.set_camera_readbacks(exposure_time=1.0)  # other readbacks keep it
    qapp.processEvents()
    assert widget._status_label.text().startswith("Acquiring | ")
    widget.set_camera_readbacks(acquiring=False, num_images_counter=1)
    qapp.processEvents()
    assert widget._status_label.text().startswith("Idle | 1 image | 0.0 FPS")
    widget.set_camera_readbacks(num_images_counter=12)
    qapp.processEvents()
    assert widget._status_label.text().startswith("Idle | 12 images | ")

    # PV mode: follows Acquire_RBV, and is unknown again once not following.
    pv_widget = NTNDAViewerWidget("DEV:", show_camera_controls=True)
    pv_widget._current_image = np.zeros((2, 3), dtype=np.uint8)
    pv_widget.connect_stream()
    monitors = {
        c.args[0]: c.args[1] for c in context_cls.return_value.monitor.call_args_list
    }
    monitors["DEV:cam1:Acquire_RBV"](1)
    monitors["DEV:cam1:NumImagesCounter_RBV"](3)
    qapp.processEvents()
    assert pv_widget._status_label.text().startswith("Acquiring | 3 images | ")
    pv_widget.disconnect_stream()
    assert pv_widget._status_label.text().startswith("0.0 FPS")


@pytest.mark.usefixtures("mock_pg")
def test_widget_camera_mixed_sources(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer import CameraControls, CameraPV, NTNDAViewerWidget

    mocker.patch("ntnda_qt_viewer._widget.NTNDAProvider")
    ctxt = mocker.patch("ntnda_qt_viewer._epics.Context").return_value
    set_exposure = MagicMock()
    widget = NTNDAViewerWidget(
        "DEV:",
        show_camera_controls=True,
        camera_controls=CameraControls(
            exposure_time=set_exposure,
            acquire=CameraPV("X:Go", "X:Busy"),
            num_images="X:Count",
            num_images_counter="X:Taken",
        ),
    )
    bar = widget._camera_bar

    def enabled() -> dict[str, bool]:
        return {key: c.isEnabled() for key, c in bar._controls.items()}

    # Only configured controls are shown.
    assert {k: not w.isHidden() for k, w in bar._shown_widgets.items()} == {
        "acquiring": True,
        "exposure_time": True,
        "image_mode": False,
        "trigger_mode": False,
        "num_images": True,
    }
    # Callbacks work right away; PV-backed controls once connected.
    assert enabled() == {
        "exposure_time": True,
        "num_images": False,
        "image_mode": False,
        "trigger_mode": False,
        "acquiring": False,
    }
    widget.connect_stream()
    # PV names are suffixes of the prefix.
    monitors = {c.args[0]: c.args[1] for c in ctxt.monitor.call_args_list}
    assert set(monitors) == {"DEV:X:Busy", "DEV:X:Count", "DEV:X:Taken"}
    assert enabled() == {
        "exposure_time": True,
        "num_images": True,
        "image_mode": False,
        "trigger_mode": False,
        "acquiring": True,
    }

    bar.setpoint_requested.emit("exposure_time", 0.5)
    bar.setpoint_requested.emit("num_images", 4)
    bar.setpoint_requested.emit("acquiring", True)
    set_exposure.assert_called_once_with(0.5)
    assert [(c.args[0], c.args[1]) for c in ctxt.put.call_args_list] == [
        ("DEV:X:Count", 4),
        ("DEV:X:Go", 1),
    ]

    # Disconnecting clears only the PV readbacks, not ones reported from outside.
    widget.set_camera_readbacks(exposure_time=0.5)
    monitors["DEV:X:Count"](4)
    qapp.processEvents()
    widget.disconnect_stream()
    assert _bar_texts(widget)["exposure"] == "0.5"
    assert _bar_texts(widget)["images"] == ""

    # Changing the prefix moves every camera PV with it.
    ctxt.monitor.reset_mock()
    widget._prefix_edit.setText("OTHER:")
    widget.connect_stream()
    monitored = {c.args[0] for c in ctxt.monitor.call_args_list}
    assert monitored == {"OTHER:X:Busy", "OTHER:X:Count", "OTHER:X:Taken"}


@pytest.mark.usefixtures("mock_pg")
def test_widget_use_ca_for_all_pvs(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer import NTNDAViewerWidget

    mocker.patch("ntnda_qt_viewer._widget.NTNDAProvider")
    p4p_context = mocker.patch("ntnda_qt_viewer._epics.Context")
    camonitor = mocker.patch("ntnda_qt_viewer._epics.camonitor")
    caput = mocker.patch("ntnda_qt_viewer._epics.caput", new_callable=mocker.AsyncMock)
    caget = mocker.patch(
        "ntnda_qt_viewer._epics.caget", new_callable=mocker.AsyncMock, return_value=7
    )

    widget = NTNDAViewerWidget(
        "DEV:Array",
        raw_waveform=True,
        image_shape=(4, 4),
        use_ca=True,
        show_camera_controls=True,
        cam_suffix="cam1:",
    )
    widget.connect_stream()
    assert {c.args[0] for c in camonitor.call_args_list} == {
        "DEV:Arraycam1:AcquireTime_RBV",
        "DEV:Arraycam1:ImageMode_RBV",
        "DEV:Arraycam1:TriggerMode_RBV",
        "DEV:Arraycam1:NumImages_RBV",
        "DEV:Arraycam1:NumImagesCounter_RBV",
        "DEV:Arraycam1:Acquire_RBV",
    }
    widget._camera_bar.setpoint_requested.emit("exposure_time", 0.25)

    # ROI PVs go over CA too.
    widget._current_image = np.zeros((4, 4), dtype=np.uint8)
    widget._write_roi(0, 1, 1, 2, 2)
    client = widget._ensure_roi_client()
    assert client.get("DEV:ArrayROI1:MinX") == 7

    widget.disconnect_stream()
    p4p_context.assert_not_called()
    puts = {c.args for c in caput.await_args_list}
    assert ("DEV:Arraycam1:AcquireTime", 0.25) in puts
    assert ("DEV:ArrayROI1:SizeX", 2) in puts
    caget.assert_awaited_with("DEV:ArrayROI1:MinX", timeout=5.0)


@pytest.mark.usefixtures("mock_pg")
def test_widget_camera_bar_hidden_without_controls(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer import CameraControls, NTNDAViewerWidget

    mocker.patch("ntnda_qt_viewer._widget.NTNDAProvider")
    mocker.patch("ntnda_qt_viewer._epics.Context")
    widget = NTNDAViewerWidget(
        "DEV:",
        show_camera_controls=True,
        camera_controls=CameraControls(num_images_counter="Count"),
    )
    widget.show()
    # Nothing to set, so no empty bar; the counter still reaches the status bar.
    assert not widget._camera_bar.isVisible()
    assert widget.camera_controls_visible
    widget.close()
