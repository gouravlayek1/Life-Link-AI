import numpy as np
import pytest

from lifelink_detector.backends import BlobTracker, YoloTracker
from lifelink_detector.gps import CsvGps, FixedGps


def test_csv_gps_interpolates_and_clamps(tmp_path):
    f = tmp_path / "g.csv"
    f.write_text("t,lat,lon\n0,10,20\n\n10,20,40\n")
    g = CsvGps(str(f))
    assert g.at(5) == pytest.approx((15, 30))
    assert g.at(-1) == (10, 20) and g.at(99) == (20, 40)


def test_gps_validation(tmp_path):
    f = tmp_path / "g.csv"
    f.write_text("0,95,0\n")
    with pytest.raises(ValueError):
        CsvGps(str(f))
    with pytest.raises(ValueError):
        FixedGps(0, 181)


def test_blob_tracker_keeps_ids_and_classes():
    bt = BlobTracker()
    ids = []
    for i in range(5):
        frame = np.full((100, 200, 3), (160, 185, 170), np.uint8)
        frame[40:60, 10 + 6 * i:50 + 6 * i] = (0, 0, 230)       # red -> car
        frame[10:30, 150:170] = (230, 40, 0)                    # blue -> truck
        obs = bt.process(frame, i / 30)
        ids.append({o.cls: o.track_id for o in obs})
    assert all(d == ids[0] for d in ids) and set(ids[0]) == {"car", "truck"}


def test_yolo_class_map_by_name_and_fallback():
    assert YoloTracker.build_class_map(None)[3] == "motorcycle"
    m = YoloTracker.build_class_map({0: "auto_rickshaw", 1: "Rickshaw", 2: "car", 3: "dog"})
    assert m == {0: "auto_rickshaw", 1: "auto_rickshaw", 2: "car"}


def test_yolo_process_parses_ultralytics_style_results():
    class T:  # minimal stand-in for a torch tensor
        def __init__(self, v): self.v = v
        def int(self): return self
        def cpu(self): return self
        def tolist(self): return self.v

    class Boxes:
        id, xyxy, cls = T([7, 8]), T([[0, 0, 10, 20], [5, 5, 9, 9]]), T([2, 16])

    class Model:
        names = {2: "car", 16: "dog"}
        def track(self, frame, **kw):
            assert kw["persist"] and kw["tracker"] == "bytetrack.yaml"
            return [type("R", (), {"boxes": Boxes})()]

    obs = YoloTracker(model=Model()).process(np.zeros((10, 10, 3), np.uint8), 1.5)
    assert [(o.track_id, o.cls, o.t) for o in obs] == [(7, "car", 1.5)]


def test_yolo_missing_ultralytics_is_friendly():
    with pytest.raises(ImportError, match="pip install ultralytics"):
        YoloTracker("w.pt")
