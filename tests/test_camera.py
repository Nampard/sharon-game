from mugunghwa import camera as camera_mod
from mugunghwa.camera import Camera


class FakeCap:
    def __init__(self, ok):
        self.ok = ok

    def isOpened(self):
        return self.ok

    def release(self):
        pass

    def read(self):
        return False, None


def test_missing_saved_camera_falls_back_to_zero(monkeypatch):
    tried = []

    def fake_open(index, w, h):
        tried.append(index)
        return FakeCap(index == 0)

    monkeypatch.setattr(camera_mod, "open_camera", fake_open)
    cam = Camera(1, 640, 480)
    cam.try_open(0.0)
    assert tried == [1, 0]
    assert cam.index == 0 and cam.running and cam.error is None
    assert "0번" in cam.notice
    cam.stop()


def test_manual_switch_to_missing_camera_does_not_fall_back(monkeypatch):
    monkeypatch.setattr(camera_mod, "open_camera", lambda i, w, h: FakeCap(i == 0))
    cam = Camera(0, 640, 480)
    cam.try_open(0.0)
    cam.switch(3, 1.0)
    assert cam.index == 3 and not cam.running and "3번" in cam.error
    cam.stop()
