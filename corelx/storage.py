import os
import re
import stat
import tempfile
from pathlib import Path

from .model import Fault


def plain(path):
    for entry in (path, *path.parents):
        try:
            meta = entry.lstat()
        except FileNotFoundError:
            continue
        if entry.is_symlink() or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise Fault("PATH", "Links and reparse points are forbidden.")


class Storage:
    def __init__(self, root):
        self.root = Path(root).absolute()

    def directory(self):
        plain(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="run-", dir=self.root))

    def destination(self, stem, suffix):
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", stem)
                or Path(stem).is_reserved() or suffix not in {".cdr", ".pdf", ".png", ".svg"}):
            raise Fault("PATH", "Invalid output name.")
        final = self.root / (stem + suffix)
        plain(final)
        if os.path.lexists(final):
            raise Fault("EXISTS", "Choose a new output name.")
        return final

    def publish(self, stem, suffix, writer, verify):
        final = self.destination(stem, suffix)
        with tempfile.TemporaryDirectory(prefix="stage-", dir=self.root) as tmp:
            stage = Path(tmp) / ("proof" + suffix)
            writer(stage)
            plain(stage)
            details = verify(stage)
            plain(final)
            try:
                os.link(stage, final)  # Atomic no-replace publication on the local NTFS volume.
            except FileExistsError:
                raise Fault("EXISTS", "Choose a new output name.") from None
        return {"path": str(final), **details}
