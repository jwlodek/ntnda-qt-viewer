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


def test_camera_callbacks_validation() -> None:
    from ntnda_qt_viewer import CameraCallbacks

    exposure = MagicMock()
    callbacks = CameraCallbacks(set_exposure_time=exposure, image_modes=["A"])  # type: ignore[arg-type]
    assert callbacks.image_modes == ("A",)
    assert callbacks.choices()["trigger_mode"] == ("Internal", "External")
    assert callbacks.callback_for("exposure_time") is exposure
    assert callbacks.callback_for("acquiring") is None
    with pytest.raises(ValueError, match="image_modes"):
        CameraCallbacks(image_modes=())
    with pytest.raises(ValueError, match="trigger_modes"):
        CameraCallbacks(trigger_modes=[])  # type: ignore[arg-type]


@pytest.mark.usefixtures("mock_pg")
def test_widget_camera_callback_mode(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer import CameraCallbacks, NTNDAViewerWidget

    mocker.patch("ntnda_qt_viewer._widget.NTNDAProvider")
    context = mocker.patch("ntnda_qt_viewer._camera.Context")
    set_exposure = MagicMock()
    set_acquire = MagicMock(side_effect=RuntimeError("camera busy"))
    widget = NTNDAViewerWidget(
        "DEV:",
        show_camera_controls=True,
        camera_callbacks=CameraCallbacks(
            set_exposure_time=set_exposure,
            set_acquire=set_acquire,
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
    context_cls = mocker.patch("ntnda_qt_viewer._camera.Context")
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
    assert kwargs["camera_callbacks"] is None


@pytest.mark.usefixtures("mock_pg")
def test_widget_status_bar_shows_acquire_state(
    mocker: MockerFixture, qapp: QCoreApplication
) -> None:
    from ntnda_qt_viewer import CameraCallbacks, NTNDAViewerWidget

    mocker.patch("ntnda_qt_viewer._widget.NTNDAProvider")
    context_cls = mocker.patch("ntnda_qt_viewer._camera.Context")

    widget = NTNDAViewerWidget("DEV:", camera_callbacks=CameraCallbacks())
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
