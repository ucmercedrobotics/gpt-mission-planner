"""Where the planner's files live, independent of the working directory.

Everything the package ships (prompts, schemas, the web UI, the default
config) is located relative to this file, so the planner behaves the same
whether it runs from a checkout, an installed wheel, or the Docker image.
Files a user supplies (configs, context prompts, extra schemas) are looked up
relative to the working directory first, so a project folder can override
or extend what the package ships.
"""

import os
from pathlib import Path

PACKAGE_DIR: Path = Path(__file__).resolve().parent
SCHEMAS_DIR: Path = PACKAGE_DIR / "schemas"
CONFIG_DIR: Path = PACKAGE_DIR / "config"
WEB_DIR: Path = PACKAGE_DIR / "web"
SYSTEM_PROMPTS_DIR: Path = PACKAGE_DIR / "system_prompts"
CONTEXT_DIR: Path = PACKAGE_DIR / "resources" / "context"

DEFAULT_CONFIG: Path = CONFIG_DIR / "localhost.yaml"
# Environment variable that selects the config for `gmp run` and `gmp serve`.
CONFIG_ENV_VAR: str = "GMP_CONFIG"
# A user's own config, picked up from the working directory.
LOCAL_CONFIG_NAME: str = "gmp.yaml"


def config_path(explicit: str | os.PathLike | None = None) -> Path:
    """The config to load.

    In order: `explicit` (--config), $GMP_CONFIG, ./gmp.yaml, the packaged
    default.
    """
    chosen = explicit or os.getenv(CONFIG_ENV_VAR)
    if chosen:
        return resolve_path(chosen)
    local = Path.cwd() / LOCAL_CONFIG_NAME
    if local.is_file():
        return local.resolve()
    return DEFAULT_CONFIG


def resolve_path(
    candidate: str | os.PathLike, config_file: str | os.PathLike | None = None
) -> Path:
    """Resolve a path named in a config file.

    Tried in order: as given (absolute, or relative to the working directory),
    relative to the config file's folder, relative to the package, relative to
    the packaged config folder (so a gmp.yaml anywhere can still name a
    shipped `farm_polygons/...` file). When none exists, the working-directory
    reading is returned so errors name it.
    """
    path = Path(candidate).expanduser()
    if path.is_absolute():
        return path

    cwd_resolved = path.resolve()
    if cwd_resolved.exists():
        return cwd_resolved

    if config_file is not None:
        config_relative = (Path(config_file).resolve().parent / path).resolve()
        if config_relative.exists():
            return config_relative

    for base in (PACKAGE_DIR, CONFIG_DIR):
        packaged = (base / path).resolve()
        if packaged.exists():
            return packaged

    return cwd_resolved


def schema_search_dirs() -> list[Path]:
    """Folders searched for XSDs: ./schemas (user-supplied), then the packaged ones."""
    dirs = [Path.cwd() / "schemas", SCHEMAS_DIR]
    return list(dict.fromkeys(d.resolve() for d in dirs))


def resolve_schema(label: str) -> str:
    """Turn a schema label such as 'schemas/amiga_btcpp.xsd' into a readable file.

    Labels are what prompts show and what the model writes into
    `schema_location`, so they stay short and stable. A label that is itself
    a readable path is used as is; otherwise its file name is looked up in
    `schema_search_dirs()`. Unresolvable labels are returned unchanged so the
    caller's error names them.
    """
    if Path(label).is_file():
        return label
    name = Path(label).name
    for directory in schema_search_dirs():
        candidate = directory / name
        if candidate.is_file():
            return str(candidate)
    return label


def resolve_system_prompt(value: str | None, config_file: str | os.PathLike) -> str:
    """`planner.generation.system_prompt`: a packaged prompt's name, or the path
    of a `.j2` file (resolved like any config path). Defaults to "default".
    Raises RuntimeError at startup rather than on the first request."""
    value = (value or "default").strip()
    if value.endswith(".j2"):
        path = resolve_path(value, config_file)
        if not path.is_file():
            raise RuntimeError(f"planner.generation.system_prompt: {value} not found.")
        return str(path)
    if not (SYSTEM_PROMPTS_DIR / f"{value}.j2").is_file():
        raise RuntimeError(
            f"planner.generation.system_prompt: no packaged prompt '{value}'. Use "
            "'default', or the path of a .j2 file such as "
            "experiments/system_prompts/icra_2026.j2."
        )
    return value
