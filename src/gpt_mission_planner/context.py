from jinja2 import Environment, FileSystemLoader

from gpt_mission_planner.paths import SYSTEM_PROMPTS_DIR


def load_template(template_name: str, variables: dict = None) -> str:
    if variables is None:
        variables = {}

    env = Environment(
        loader=FileSystemLoader(SYSTEM_PROMPTS_DIR),
        trim_blocks=True,
        # lstrip_blocks=True,
    )

    template = env.get_template(f"{template_name}.j2")

    return template.render(**variables)
