"""Versioned reviewed datasets and atomic active-version changes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

from .exam_blueprint import section_topic


VERSION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")


def load_dataset(path: Path) -> tuple[dict[str, dict[str, Any]], str]:
    package = json.loads(path.read_text(encoding="utf-8"))
    if package.get("schema_version") != 1 or package.get("status") != "reviewed_package":
        raise ValueError("Only reviewed packages can power exams")
    records = package.get("questions")
    if not isinstance(records, list) or package.get("question_count") != len(records):
        raise ValueError("Invalid package question count")
    if "content_sha256" in package:
        actual = hashlib.sha256(json.dumps(
            records, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        if actual != package["content_sha256"]:
            raise ValueError("Package content hash differs from questions")
    version = package.get("dataset_version")
    if not isinstance(version, str) or not VERSION_PATTERN.fullmatch(version):
        raise ValueError("Invalid package version")
    by_id: dict[str, dict[str, Any]] = {}
    for record in records:
        key = record["id"]
        choices = record["options"]
        section_topic(record["section"])
        if (
            key in by_id
            or key != f"{record['section']}:{record['number']}"
            or not record["text"].strip()
            or [item["number"] for item in choices] != list(range(1, len(choices) + 1))
            or record["correct_option"] not in {item["number"] for item in choices}
            or not record["explanation"].strip()
            or not record["pdr_references"].strip()
            or not isinstance(record.get("answer_reviewed_by"), str)
            or not record["answer_reviewed_by"].strip()
            or not isinstance(record.get("explanation_reviewed_by"), str)
            or not record["explanation_reviewed_by"].strip()
        ):
            raise ValueError(f"Invalid reviewed question {key}")
        by_id[key] = record
    if len(by_id) < 20:
        raise ValueError("At least 20 reviewed questions are needed")
    return by_id, version


def _image_source(folder: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or len(path.parts) != 2 or path.parts[0] != "illustrations" or path.suffix != ".webp":
        raise ValueError(f"Unsafe illustration path: {relative}")
    source = (folder / path).resolve()
    if not source.is_relative_to(folder.resolve()) or not source.is_file():
        raise ValueError(f"Missing illustration: {relative}")
    return source


def _catalog(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("datasets"), dict):
        raise ValueError("Invalid dataset catalog")
    if data.get("active_version") not in data["datasets"]:
        raise ValueError("Catalog active version is missing")
    return data


def _catalog_dataset_path(catalog_path: Path, relative: str) -> Path:
    path = (catalog_path.parent / relative).resolve()
    if not path.is_relative_to(catalog_path.parent.resolve()) or path.name != "dataset.json":
        raise ValueError("Unsafe catalog dataset path")
    return path


class DatasetRegistry:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self._cache: dict[str, tuple[dict[str, dict[str, Any]], Path]] = {}
        if self.path.name == "dataset.json":
            questions, version = load_dataset(self.path)
            self._static_version = version
            self._cache[version] = (questions, self.path.parent)
        else:
            self._static_version = None
            self.current()

    def _path_for(self, version: str) -> Path:
        if self._static_version is not None:
            if version != self._static_version:
                raise KeyError(version)
            return self.path
        catalog = _catalog(self.path)
        relative = catalog["datasets"].get(version)
        if not isinstance(relative, str):
            raise KeyError(version)
        return _catalog_dataset_path(self.path, relative)

    def get(self, version: str) -> tuple[dict[str, dict[str, Any]], Path]:
        path = self._path_for(version)
        if version not in self._cache:
            questions, loaded_version = load_dataset(path)
            if loaded_version != version:
                raise ValueError("Catalog version differs from package")
            self._cache[version] = (questions, path.parent)
        return self._cache[version]

    def current(self) -> tuple[str, dict[str, dict[str, Any]]]:
        version = self._static_version if self._static_version is not None else _catalog(self.path)["active_version"]
        questions, _ = self.get(version)
        return version, questions


def _write_catalog(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def activate_package(catalog_path: Path, package_path: Path) -> str:
    """Copy an immutable reviewed package, then switch the catalog last."""
    catalog_path = Path(catalog_path).resolve()
    package_path = Path(package_path).resolve()
    questions, version = load_dataset(package_path)
    images = {
        relative: _image_source(package_path.parent, relative)
        for question in questions.values() for relative in question.get("image_paths", [])
    }
    target = catalog_path.parent / "packages" / version
    if target.exists():
        if (target / "dataset.json").read_bytes() != package_path.read_bytes():
            raise FileExistsError(f"Different package already exists for {version}")
        for relative in images:
            if not (target / relative).is_file():
                raise ValueError(f"Stored package illustration is missing: {relative}")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="pdr-dataset-", dir=target.parent) as temporary:
            staging = Path(temporary) / version
            staging.mkdir()
            shutil.copy2(package_path, staging / "dataset.json")
            for relative, source in images.items():
                destination = staging / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
            staging.rename(target)
    existing = _catalog(catalog_path) if catalog_path.exists() else {
        "schema_version": 1, "active_version": version, "datasets": {},
    }
    existing["datasets"][version] = f"packages/{version}/dataset.json"
    existing["active_version"] = version
    _write_catalog(catalog_path, existing)
    return version


def select_version(catalog_path: Path, version: str) -> None:
    catalog = _catalog(catalog_path)
    if version not in catalog["datasets"]:
        raise ValueError(f"Unknown dataset version: {version}")
    path = _catalog_dataset_path(catalog_path, catalog["datasets"][version])
    _, loaded_version = load_dataset(path)
    if loaded_version != version:
        raise ValueError("Catalog version differs from package")
    catalog["active_version"] = version
    _write_catalog(catalog_path, catalog)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=Path("data/catalog.json"))
    commands = parser.add_subparsers(dest="command", required=True)
    activate = commands.add_parser("activate", help="Validate and activate a reviewed package")
    activate.add_argument("package", type=Path, help="Path to dataset.json")
    select = commands.add_parser("select", help="Switch to an already installed version")
    select.add_argument("version")
    commands.add_parser("list", help="List installed versions")
    args = parser.parse_args(argv)
    if args.command == "activate":
        print(f"Activated {activate_package(args.catalog, args.package)}")
    elif args.command == "select":
        select_version(args.catalog, args.version)
        print(f"Activated {args.version}")
    else:
        catalog = _catalog(args.catalog)
        for version in catalog["datasets"]:
            marker = "*" if version == catalog["active_version"] else " "
            print(f"{marker} {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
