"""@brief Exercise private face enrollment, persistence, and the packaged detector."""

import pytest

from simulab_desktop.simulation3d.face_access import FaceAccess, FaceObservation


class _FaceSource:
    def locate(self, faces):
        if len(faces) == 1:
            return 1, (20, 20, 80, 90), faces[0]
        return len(faces), None, None

    def feature(self, image):
        return image

    def similarity(self, first, second):
        return 1. if first == second else 0.

    def encode(self, image):
        return image

    def decode(self, data):
        return data if data in {b"first face", b"second face"} else None


def test_face_enrollment_requires_one_current_face_and_persists(tmp_path):
    faces = tmp_path / "faces"
    now = [1.]
    source = _FaceSource()
    gate = FaceAccess(faces, backend=source, clock=lambda: now[0])
    with pytest.raises(ValueError, match="Show one face"):
        gate.register()
    first = gate.observe([b"first face"])
    assert first.registerable and not first.matched and first.registered_count == 0
    assert not faces.exists()

    now[0] += 1.
    with pytest.raises(ValueError, match="Show one face"):
        gate.register()
    gate.observe([b"first face"])
    gate.invalidate()
    with pytest.raises(ValueError, match="Show one face"):
        gate.register()
    gate.observe([b"first face"])
    registered = gate.register()
    assert registered.parent == faces and registered.read_bytes() == b"first face"

    (faces / "face-damaged.png").write_bytes(b"invalid registration")
    reopened = FaceAccess(faces, backend=source)
    match = reopened.observe([b"first face"])
    assert match.matched and match.registered_count == 1
    unknown = reopened.observe([b"second face"])
    assert unknown.registerable and not unknown.matched
    multiple = reopened.observe([b"first face", b"second face"])
    assert multiple.face_count == 2 and not multiple.registerable and not multiple.matched
    with pytest.raises(ValueError, match="Show one face"):
        reopened.register()


def test_bundled_opencv_models_load_and_ignore_blank_camera_frame(tmp_path):
    pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    gate = FaceAccess(tmp_path / "faces")
    assert gate.observe(np.zeros((240, 320, 3), dtype=np.uint8)) == FaceObservation()
