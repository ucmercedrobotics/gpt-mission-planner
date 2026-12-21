"""Locating and fingerprinting the robot XSDs.

Robots identify their action pool by schema stem ("amiga_btcpp"). The planner
has to turn that into a path it can put in the prompt and validate against, and
it is worth knowing when the robot's copy of the XSD differs from ours.

XSDs are looked up in `./schemas` first (user-supplied robots), then in the
schemas shipped with the package.
"""

import hashlib
from pathlib import Path
from typing import Optional

from gpt_mission_planner.paths import SCHEMAS_DIR, schema_search_dirs

__all__ = [
    "SCHEMAS_DIR",
    "schema_stem",
    "schema_path",
    "schema_exists",
    "list_schema_stems",
    "hash_schema",
    "schema_hashes",
]


def schema_stem(value: str) -> str:
    """Normalise 'schemas/amiga_btcpp.xsd', 'amiga_btcpp.xsd' or the bare stem."""
    value = value.strip()
    if value.endswith(".xsd"):
        value = value[: -len(".xsd")]
    return value.rsplit("/", 1)[-1]


def _dirs(schemas_dir: Optional[Path]) -> list[Path]:
    return [schemas_dir] if schemas_dir is not None else schema_search_dirs()


def _find(stem: str, schemas_dir: Optional[Path] = None) -> Optional[Path]:
    for directory in _dirs(schemas_dir):
        path = directory / f"{schema_stem(stem)}.xsd"
        if path.is_file():
            return path
    return None


def schema_path(stem: str) -> str:
    """Label to put in `schema_paths` / `schema_location`: 'schemas/<stem>.xsd'.

    The label is stable wherever the package is installed;
    `paths.resolve_schema` maps it to the file when it has to be read.
    """
    return f"schemas/{schema_stem(stem)}.xsd"


def schema_exists(stem: str, schemas_dir: Optional[Path] = None) -> bool:
    return _find(stem, schemas_dir) is not None


def list_schema_stems(schemas_dir: Optional[Path] = None) -> list[str]:
    stems: set[str] = set()
    for directory in _dirs(schemas_dir):
        if directory.exists():
            stems.update(p.stem for p in directory.glob("*.xsd") if p.is_file())
    return sorted(stems)


def hash_schema(stem: str, schemas_dir: Optional[Path] = None) -> Optional[str]:
    path = _find(stem, schemas_dir)
    if path is None:
        return None
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def schema_hashes(schemas_dir: Optional[Path] = None) -> dict[str, Optional[str]]:
    """stem -> sha256, for every XSD the planner has."""
    return {
        stem: hash_schema(stem, schemas_dir) for stem in list_schema_stems(schemas_dir)
    }
