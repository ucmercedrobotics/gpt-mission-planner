import logging
import sys

from lxml import etree

from xml_types import ControlTags, ConditionalTags

# Promela types of the model; the action pool comes from the robot's schema(s)
PROMELA_TYPES: str = """mtype = {{ {actions} }}; // actions of the robot's schema

typedef Action {{
    mtype actionType; // type of action
}};

typedef Task {{
    Action action;
}};
"""

SENSOR_FN: str = """
proctype select_{}() {{
    d_step {{
        int i;
        select (i : {}..{});
        {} = i;
        printf("{}: %d\\n", {});
    }}
}}
"""


class PromelaCompiler:
    def __init__(self, actions: list[str], logger: logging.Logger):
        # every element of the schema's ActionGroup is a task in the model
        self.actions: set[str] = set(actions)
        self.promela_template: str = PROMELA_TYPES.format(actions=", ".join(actions))
        self.logger: logging.Logger = logger
        # this is to be given to LLM to match syntax with object names in PML
        self.task_names: str = ""
        # keeping track of specific sensors used from list
        self.sensors_used: list[str] = []
        self.globals_used: list[str] = []
        self.xml_comp_to_promela: dict = {
            "lt": "<",
            "lte": "<=",
            "gt": ">",
            "gte": ">=",
            "eq": "==",
            "neq": "!=",
        }

    def init_xml_tree(self, xml_file: str) -> None:
        self.root: etree._Element = etree.fromstring(xml_file)

    def parse_code(self) -> str:
        promela_code: str = self.promela_template
        task_defs: list[str] = []
        execution_calls: list[str] = []
        self.reset()

        task_sequence: etree._Element = self.root.find("BehaviorTree").find("Sequence")

        self._define_tree(task_sequence, task_defs, execution_calls)

        self.task_names = "".join(task_defs)
        global_list: list[str] = [f"int {x};\n" for x in self.globals_used]

        # Concatenate task definitions and execution calls
        promela_code += "\n"
        promela_code += self.task_names
        promela_code += "\n"
        promela_code += "".join(global_list)
        # no `atomic`: the LTL may order goals, so SPIN must see each task's step
        promela_code += "\ninit {\n    {\n"
        promela_code += "".join(execution_calls)
        promela_code += "\n    }\n}"

        return promela_code

    def get_promela_template(self) -> str:
        return self.promela_template

    def get_task_names(self) -> str:
        return self.task_names

    def get_globals(self) -> str:
        return "".join([f"int {g};\n" for g in self.globals_used])

    def reset(self) -> None:
        self.task_names = ""
        # keeping track of specific sensors used from list
        self.sensors_used = []
        self.globals_used = []

    def _define_tree(
        self,
        sequence: etree._Element,
        task_defs: list[str],
        execution_calls: list[str],
        indent: str = "    ",
        fallback: bool = False,
    ):
        else_statement: str = ":: else ->"
        sequence_count: int = len(sequence.findall("Sequence"))

        for t in sequence:
            if t.tag == ControlTags.Sequence:
                # recurse
                self._define_tree(t, task_defs, execution_calls, indent)
                sequence_count -= 1
                if fallback:
                    if sequence_count > 0:
                        execution_calls.append(indent[:-4] + else_statement + "\n")
                    else:
                        execution_calls.append(indent[:-4] + else_statement + " skip\n")
                    fallback = False
            elif t.tag == ControlTags.Fallback:
                execution_calls.append(indent + "if\n")
                execution_calls.append(indent + ":: ")
                self._define_tree(t, task_defs, execution_calls, indent + "    ", True)
                execution_calls.append(indent + "fi\n")
            elif t.tag in (
                ControlTags.RetryUntilSuccessful,
                ControlTags.ReactiveSequence,
            ):
                # modeled as a single successful pass through children
                self._define_tree(t, task_defs, execution_calls, indent)
            elif t.tag == ControlTags.Parallel:
                pass  # TODO
            elif t.tag in self.actions:
                if t.get("name") is not None:
                    task_defs.append("Task " + t.get("name") + ";\n")
                    execution_calls.append(
                        indent + t.get("name") + ".action.actionType = " + t.tag + ";\n"
                    )
                # we assume its a Condition
            elif t.tag in ConditionalTags.__dict__.values():
                if t.tag == ConditionalTags.AssertTrue:
                    result: str = t.get("result")
                    if result is not None:
                        execution_calls.insert(
                            -2,
                            (
                                indent[:-4]
                                + "select ({} : {}..{});\n\n".format(
                                    result[1:-1], "0", "1"
                                )
                            ),
                        )
                        execution_calls.append(f"{result[1:-1]} == 1 ->\n")
                        self._add_global(result[1:-1])
                    continue
                elif t.tag == ConditionalTags.CheckValue:
                    val: str = t.get("value")
                    threshold: str = t.get("threshold")
                    comp: str = t.get("comp")
                    execution_calls.insert(
                        -2,
                        (
                            indent[:-4]
                            + "select ({} : {}..{});\n\n".format(
                                val[1:-1],
                                str(int(threshold) - 1),
                                str(int(threshold) + 1),
                            )
                        ),
                    )
                    if val is not None and threshold is not None and comp is not None:
                        execution_calls.append(
                            f"{val[1:-1]} {self.xml_comp_to_promela[comp]} {threshold} ->\n"
                        )
                        self._add_global(val[1:-1])
                    continue
            else:
                self.logger.warning(f"Unknown tag in XML: {t.tag}")

    def _add_global(self, action_type: str) -> str:
        self.globals_used.append(action_type)
        return action_type


def main():
    logger: logging.Logger = logging.getLogger(__name__)
    logging.basicConfig(level=logging.DEBUG)

    from utils.xml_utils import schema_actions

    # usage: promela_compiler.py <mission.xml> <schema.xsd>
    pc: PromelaCompiler = PromelaCompiler(schema_actions([sys.argv[2]]), logger)
    with open(sys.argv[1]) as fp:
        xml: str = fp.read()

    pc.init_xml_tree(xml)
    logger.info(pc.parse_code())


if __name__ == "__main__":
    main()
