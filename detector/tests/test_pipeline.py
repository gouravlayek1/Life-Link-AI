import pytest

from lifelink_detector.backends import BlobTracker
from lifelink_detector.client import IncidentClient
from lifelink_detector.gps import FixedGps
from lifelink_detector.pipeline import DetectorPipeline, PipelineConfig, SourceError
from lifelink_detector.rules import AccidentRuleEngine


def run_video(path, **cfg):
    out = []
    pipe = DetectorPipeline(BlobTracker(), AccidentRuleEngine(),
                            IncidentClient("http://x", dry_run=True, out=open("/dev/null", "w")),
                            FixedGps(17.385, 78.4867), PipelineConfig(**cfg))
    return pipe.run(str(path))


def test_collision_video(demo_videos):
    res = run_video(demo_videos["collision"])
    assert [e for e in res.events if e.escalates and e.kind == "collision"]
    assert len(res.reports) == 1
    sig = res.reports[0].payload["signals"]
    assert sig["motionless_seconds"] >= 3.0 and set(sig["vehicles"]) == {"car", "truck"}


def test_fallen_rider_video(demo_videos):
    res = run_video(demo_videos["fallen_rider"])
    assert [e for e in res.events if e.kind == "fallen_rider"]
    sig = res.reports[0].payload["signals"]
    assert sig["rider_down"] and sig["vehicles"] == ["two_wheeler"]
    assert sig["motionless_seconds"] >= 3.0


def test_normal_video_has_no_escalating_events(demo_videos):
    res = run_video(demo_videos["normal"])
    assert res.frames == 420
    assert [e for e in res.events if e.escalates] == []
    assert res.reports == []


def test_unopenable_source():
    with pytest.raises(SourceError):
        run_video("/nonexistent/clip.mp4")
