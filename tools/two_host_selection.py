"""pytest plugin, loaded by `scripts/pip_suite_gate.sh` (`-p tools.two_host_selection`): does THIS run's collection
cover the two-host gate's test file?

The answer is pytest's own: a run covers the file when pytest collected any node whose path is that file, however the
selection named it (a directory above it, the file, a node id, `./` or `..` segments, doubled or native separators, an
absolute path, a symlinked directory, a path given in the extra pytest arguments). `-k` / `--deselect` narrowing happens
after collection, so a covered file whose positive test is deselected still counts as covered, which is the point: the
entrypoint then requires the positive test's executed-case markers.

Paths are compared by identity of the file (`os.path.realpath` + `os.path.normcase` on both sides), never as strings.
The target is `PYTHSCRIBE_TWO_HOST_TARGET` (a native absolute path); the verdict is appended to the run's marker file
(`PYTHSCRIBE_TWO_HOST_MARKERS`) as `selection\\t1` or `selection\\t0` when collection finishes. No line (the plugin not
loaded, collection interrupted) means "covered" to the entrypoint: it fails closed.

The verdict is advisory: only a PARTIAL (developer) run can be exempted by `selection\\t0`. A FULL run, the release
and CI mode, requires the markers whatever this plugin writes; there the verdict only feeds the consistency check
(`selection\\t0` while the positive test completed is RED).
"""
from __future__ import annotations

import os

TARGET_ENV = "PYTHSCRIBE_TWO_HOST_TARGET"
MARKERS_ENV = "PYTHSCRIBE_TWO_HOST_MARKERS"


def canonical(path, pathmod=os.path) -> str:
    """The file's identity for comparison: symlinks and dot segments resolved, separators and case as the platform
    compares them (`pathmod` is `os.path`; the selection control passes `ntpath` / `posixpath` to check both)."""
    return pathmod.normcase(pathmod.realpath(os.fspath(path)))


class _Selection:
    def __init__(self, target: str):
        self.target = canonical(target)
        self.covered = False

    def pytest_collectreport(self, report):
        if self.covered:
            return
        for node in report.result:
            p = getattr(node, "path", None)
            if p is not None and canonical(p) == self.target:
                self.covered = True
                return

    def pytest_collection_finish(self, session):
        markers = os.environ.get(MARKERS_ENV)
        if markers:
            with open(markers, "a", encoding="utf-8") as fh:
                fh.write(f"selection\t{1 if self.covered else 0}\n")


def pytest_configure(config):
    target = os.environ.get(TARGET_ENV)
    if target:
        config.pluginmanager.register(_Selection(target), "two-host-selection")
