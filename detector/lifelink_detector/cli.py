"""Command line entry point: ``python -m lifelink_detector``."""
from __future__ import annotations

import argparse
import logging
import sys
from typing import Optional, Sequence

from .client import IncidentClient
from .gps import CsvGps, FixedGps
from .pipeline import DetectorPipeline, PipelineConfig, SourceError
from .rules import AccidentRuleEngine, RuleConfig


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="lifelink_detector",
        description="Detect road accidents in dashcam video and report them to the "
                    "LIFE-LINK AI backend (decision support, not an autonomous system).")
    p.add_argument("--source", required=True,
                   help="video file, stream URL, or camera index such as 0")
    p.add_argument("--api", default="http://localhost:8000", help="backend base URL")
    p.add_argument("--lat", type=float, help="fixed latitude of the camera")
    p.add_argument("--lon", type=float, help="fixed longitude of the camera")
    p.add_argument("--gps-csv", help="CSV of t,lat,lon (video seconds) instead of --lat/--lon")
    p.add_argument("--backend", choices=["blobs", "yolo"], default="blobs",
                   help="blobs = colour-rectangle demo backend; yolo = ultralytics (default: blobs)")
    p.add_argument("--weights", default="yolov8n.pt", help="YOLO weights (yolo backend)")
    p.add_argument("--conf", type=float, default=0.35, help="YOLO confidence threshold")
    p.add_argument("--device-id", default="dashcam-01", help="sent as reporter_id")
    p.add_argument("--confirm-seconds", type=float, default=4.0,
                   help="video seconds to wait after an event before posting, so "
                        "motionless_seconds is meaningful (default 4)")
    p.add_argument("--cooldown", type=float, default=30.0,
                   help="seconds before the same track may fire again / another incident is posted")
    p.add_argument("--metres-per-pixel", type=float,
                   help="calibration for impact speed; default assumes real-world vehicle widths")
    p.add_argument("--realtime", action="store_true", help="throttle file playback to its fps")
    p.add_argument("--show", action="store_true", help="show a debug window (needs GUI OpenCV)")
    p.add_argument("--dry-run", action="store_true", help="print payloads instead of POSTing")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(message)s", stream=sys.stderr)

    try:
        if args.gps_csv:
            gps = CsvGps(args.gps_csv)
        elif args.lat is not None and args.lon is not None:
            gps = FixedGps(args.lat, args.lon)
        else:
            parser.error("give --lat and --lon, or --gps-csv")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    if args.backend == "yolo":
        from .backends import YoloTracker
        try:
            backend = YoloTracker(args.weights, conf=args.conf)
        except ImportError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    else:
        from .backends import BlobTracker
        backend = BlobTracker()

    engine = AccidentRuleEngine(RuleConfig(cooldown_s=args.cooldown,
                                           metres_per_pixel=args.metres_per_pixel))
    pipeline = DetectorPipeline(
        backend, engine, IncidentClient(args.api, dry_run=args.dry_run), gps,
        PipelineConfig(confirm_seconds=args.confirm_seconds, cooldown_s=args.cooldown,
                       realtime=args.realtime, reporter_id=args.device_id, show=args.show))
    try:
        result = pipeline.run(args.source)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130

    delivered = sum(r.delivered for r in result.reports)
    failed = sum(r.error is not None for r in result.reports)
    print(f"{result.frames} frames, {len(result.events)} events, "
          f"{len(result.reports)} incidents ({delivered} delivered, {failed} failed"
          f"{', dry run' if args.dry_run else ''})", file=sys.stderr)
    return 1 if failed else 0
