"""CLI wrapper: python scripts/build_real_grid.py --project ID --lat 12.928 --lon 77.633 --out data/areas/x"""
import argparse, sys, ee
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from thermo import ingest
ap = argparse.ArgumentParser()
ap.add_argument("--project", required=True); ap.add_argument("--lat", type=float, default=12.928)
ap.add_argument("--lon", type=float, default=77.633); ap.add_argument("--out", default="data/areas/blr_koramangala")
a = ap.parse_args(); ee.Initialize(project=a.project); print(ingest.build(a.lat, a.lon, a.out))
