"""可重现运行与缓存失效所用的内容指纹。"""

from __future__ import annotations

import hashlib
import importlib.metadata
from pathlib import Path

from filingtext.config import PACKAGE_DIR


def file_digest(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def content_fingerprint(paths) -> str:
    digest = hashlib.sha256()
    for path in sorted(map(Path, paths)):
        digest.update(path.name.encode())
        digest.update(bytes.fromhex(file_digest(path)))
    return digest.hexdigest()


def code_fingerprint() -> str:
    return content_fingerprint(PACKAGE_DIR.glob("*.py"))


def dictionary_fingerprint() -> str:
    return content_fingerprint((PACKAGE_DIR / "lexicons").glob("*.txt"))


def dependency_versions() -> dict:
    versions = {}
    for name in ("pandas", "numpy", "scipy", "pdfplumber", "jieba", "duckdb", "transformers", "torch"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return versions
