"""Unpack what npm and PyPI have for a release, so that a reviewer can read it.

Nothing here runs or installs. Strangers wrote these files, so only plain files are unpacked, each
one inside its own folder.
"""

from __future__ import annotations

import base64
import hashlib
import io
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from shared import lockfiles
from shared.settings import FactoryError

MAX_FILE = 2_000_000  # bytes of one file; larger ones are not code that anybody reads
MAX_RELEASE = 100_000_000  # bytes of one release, unpacked
MAX_FILES = 20_000


def get(url: str) -> bytes:
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=120) as response:
                return response.read()
        except OSError as error:
            reason = error
            time.sleep(2 * attempt)
    raise FactoryError(f"{url} could not be read: {reason}")


def download(url: str, integrity: str) -> bytes:
    """Get a file whose hash is known, in the form that npm uses: `sha512-` and then base64."""
    content = get(url)
    kind, _, expected = integrity.partition("-")
    if kind not in ("sha256", "sha512"):
        raise FactoryError(f"{url} has no hash that can be checked")
    if base64.b64encode(hashlib.new(kind, content).digest()).decode() != expected:
        raise FactoryError(f"{url} is not the file that was published")
    return content


def published(path: str, name: str, release: str) -> tuple[str, str]:
    """The file that a server installs for a release in this lockfile, and its hash."""
    if path.endswith("pnpm-lock.yaml"):
        dist = lockfiles.npm_release(name, release)[0]["dist"]
        return dist["tarball"], dist["integrity"]
    # A wheel is what runs. Without one, the source is the next best thing to read.
    files = sorted(
        lockfiles.pypi_release(name, release),
        key=lambda file: (not lockfiles.installs_on_servers(file[0]), file[0].endswith(".whl")),
    )
    if not files:
        raise FactoryError(f"{name} {release} has no files on PyPI")
    url, found = files[0]
    digest = base64.b64encode(bytes.fromhex(found.removeprefix("sha256:"))).decode()
    return url, f"sha256-{digest}"


def members(content: bytes):
    """Each plain file in an archive: its name, its size, and how to read it."""
    if zipfile.is_zipfile(io.BytesIO(content)):
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for entry in archive.infolist():
                if not entry.is_dir():
                    yield entry.filename, entry.file_size, lambda e=entry: archive.read(e)
        return
    with tarfile.open(fileobj=io.BytesIO(content)) as archive:
        for entry in archive:
            if entry.isreg():
                yield entry.name, entry.size, lambda e=entry: archive.extractfile(e).read()


def unpack(content: bytes, folder: Path) -> list[str]:
    """Write the files of an archive into the folder, and return the names of those left out."""
    left_out, total = [], 0
    for number, (name, size, read) in enumerate(members(content)):
        place = PurePosixPath(name)
        if number >= MAX_FILES or total + size > MAX_RELEASE:
            return [*left_out, f"{name} and all files after it"]
        inside = not place.is_absolute() and ".." not in place.parts and "\0" not in name
        if not inside or size > MAX_FILE:
            left_out.append(name)
            continue
        total += size
        file = folder / place
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(read())
        except OSError:  # such as a name that is too long, or a file where a folder has to be
            left_out.append(name)
    return left_out


def save(path: str, name: str, release: str, folder: Path) -> list[str]:
    """Unpack one release from a lockfile, and return the names of the files left out."""
    return unpack(download(*published(path, name, release)), folder)
