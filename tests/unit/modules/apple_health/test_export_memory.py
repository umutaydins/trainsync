"""P9.3, acceptance 1 (Gate 1, A5): a made-up export of 100k records is read with a peak RSS under a
bound, and memory does not grow with the file. Each export is read in a process of its own, and
the 100k one is compared with one of 1k records read the same way, so that the interpreter and the
imports, which both carry, cancel out.

Linux only: production reads on Linux. The peak is the child's own `VmHWM` (KiB), the high-water
mark of its memory since its `exec`: `ru_maxrss` is not, since Linux carries the RSS of the process
that started it (here pytest's) over the `exec`. The numbers measured when the bounds were set are
in `docs/log/P9.3.md` (part 1): a bound that a run passes over on a tree where nothing it measures
changed is reported, never moved.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.health_export import MadeUp

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="peak RSS is measured on Linux, where production reads"
)

KIB = 1024
# About twice the peak of the 100k read measured in part 1 (69.1 to 69.5 MiB), imports included.
CEILING_KIB = 160 * KIB
# What the 100k read may hold above the 1k one (7.9 to 9.0 MiB in part 1): the buffers fill up to
# their bounds (a MiB of XML read, 2,000 rows held, SQLite's 8 MB of pages), then nothing grows.
GROWTH_KIB = 12 * KIB

CHILD = """
import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from trainsync.modules.apple_health.export_read import ExportBounds, read_export
from trainsync.modules.apple_health.staging import Staging

upload, staging_file = Path(sys.argv[1]), Path(sys.argv[2])
with Staging(staging_file) as staging:
    found = read_export(
        upload,
        staging,
        ZoneInfo("Europe/Istanbul"),
        datetime(2026, 12, 20, tzinfo=UTC),
        ExportBounds(4 << 30, 100),
    )
assert found.fault is None, found.fault
read = sum(found.samples.values()) + sum(found.records.values()) + sum(found.left_out.values())
status = Path("/proc/self/status").read_text()
peak = next(line.split()[1] for line in status.splitlines() if line.startswith("VmHWM:"))
print(read, peak)
"""


def peak_kib(upload: Path) -> tuple[int, int]:
    """The records the read counted, and the peak RSS of the process that read them, in KiB."""
    done = subprocess.run(  # noqa: S603  (this interpreter, the made-up files' paths)
        [sys.executable, "-c", CHILD, str(upload), str(upload.with_suffix(".sqlite"))],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    records, peak = done.stdout.split()
    return int(records), int(peak)


def test_100k_records_are_read_under_a_bound_that_does_not_grow_with_the_file(
    tmp_path: Path,
) -> None:
    small_records, small = peak_kib(MadeUp(1_000).write(tmp_path / "small.zip"))
    large_records, large = peak_kib(MadeUp(100_000).write(tmp_path / "large.zip"))
    print(f"peak RSS: 1k {small} KiB ({small_records} records), 100k {large} KiB ({large_records})")
    assert large_records > 80 * small_records
    assert large < CEILING_KIB, (small, large)
    assert large - small < GROWTH_KIB, (small, large)
