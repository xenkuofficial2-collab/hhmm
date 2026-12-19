import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from kotobridge.ui import run_in_background


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_returns_result_and_keeps_event_loop_alive(app):
    ticks = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start(20)
    assert run_in_background(lambda x: (time.sleep(0.5), x * 2)[1], 21) == 42
    timer.stop()
    assert len(ticks) >= 5, "UI event loop must keep running during the background call"


def test_reraises_original_exception_type(app):
    class Custom(Exception):
        pass

    def fail():
        raise Custom("boom")

    with pytest.raises(Custom, match="boom"):
        run_in_background(fail)
    # the busy flag must be released afterwards
    assert run_in_background(lambda: 1) == 1


def test_fast_call_does_not_hang(app):
    assert run_in_background(lambda: "ok") == "ok"
