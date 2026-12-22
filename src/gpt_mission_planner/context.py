from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from gpt_mission_planner.paths import SYSTEM_PROMPTS_DIR


def load_template(template_name: str, variables: dict = None) -> str:
    """Render a system prompt: a packaged one by name (e.g. "default"), or a
    `.j2` file by path. A file may include the packaged parts, such as
    schemas.j2 and context_files.j2."""
    if variables is None:
        variables = {}

    search_path = [SYSTEM_PROMPTS_DIR]
    name = f"{template_name}.j2"
    if template_name.endswith(".j2"):
        path = Path(template_name)
        search_path.insert(0, path.parent)
        name = path.name

    env = Environment(
        loader=FileSystemLoader(search_path),
        trim_blocks=True,
        # lstrip_blocks=True,
    )

    template = env.get_template(name)

    return template.render(**variables)
