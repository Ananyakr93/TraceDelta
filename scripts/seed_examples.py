"""Seed only explicitly bundled measured example reports; never fabricate results."""
from pathlib import Path
import shutil, uuid
root=Path(__file__).resolve().parents[1]
for name in ("network","database","revision"):
    src=root/"benchmarks"/"demo"/name
    if not all((src/("report."+fmt)).is_file() for fmt in ("json","md","html")):continue
    dest=root/"data"/"investigations"/uuid.uuid5(uuid.NAMESPACE_URL,"tracedelta-measured-"+name).hex
    dest.mkdir(parents=True,exist_ok=True)
    for fmt in ("json","md","html"):
        if not (dest/("report."+fmt)).exists():shutil.copy2(src/("report."+fmt),dest/("report."+fmt))
src=root/"benchmarks"/"model"/"evaluation.json"
if src.is_file():
    dest=root/"data"/"model"/"evaluation.json";dest.parent.mkdir(parents=True,exist_ok=True)
    if not dest.exists():shutil.copy2(src,dest)
