import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def demo_videos(tmp_path_factory):
    spec = importlib.util.spec_from_file_location("make_demo_video", ROOT / "tools" / "make_demo_video.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = tmp_path_factory.mktemp("demo")
    return {name: mod.make_video(name, out) for name in mod.SCENARIOS}
