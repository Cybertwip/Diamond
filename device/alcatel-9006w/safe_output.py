# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Preserve input backups while atomically replacing generated artifacts."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile


def aliases(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return os.path.samefile(first, second)
    except (FileNotFoundError, NotADirectoryError):
        return False


def check_output_paths(outputs: list[Path], inputs: list[Path]) -> None:
    """Preflight a batch before writing any member, including its metadata."""
    for index, output in enumerate(outputs):
        for source in inputs:
            if aliases(output, source):
                raise ValueError(f"output aliases an input backup: {output}")
            if source.is_dir() and (output.exists() or output.is_symlink()):
                try:
                    output.resolve().relative_to(source.resolve())
                except ValueError:
                    pass
                else:
                    raise ValueError(f"output aliases a file inside an input directory: {output}")
        for other in outputs[:index]:
            if aliases(output, other):
                raise ValueError(f"output and metadata paths alias each other: {output}")


def write_new(path: Path, data: bytes) -> None:
    """Exclusive creation also prevents a symlink/hardlink race after preflight."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as output:
            output.write(data)
    except FileExistsError as exc:
        raise ValueError(f"output already exists and was preserved: {path}; choose a new output path") from exc


def write_atomic(path: Path, data: bytes) -> None:
    """Replace a generated output without truncating files behind links."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Resolve the containing directory once. Replacing the leaf replaces an
    # existing symlink itself, never the file it points to.
    target = path.parent.resolve() / path.name
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{path.name}.", dir=target.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
