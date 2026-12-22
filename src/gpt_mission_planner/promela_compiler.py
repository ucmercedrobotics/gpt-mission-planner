import logging
import sys

from lxml import etree

from gpt_mission_planner.xml_types import ConditionalTags, ControlTags, DecoratorTags

# Promela types of the model; the action pool comes from the robot's schema(s)
PROMELA_TYPES: str = """mtype = {{ {actions} }}; // actions of the robot's schema

typedef Action {{
    mtype actionType; // type of action
}};

typedef Task {{
    Action action;
}};
"""


class PromelaCompileError(Exception):
    """The mission uses a node the Promela model cannot represent, so it cannot
    be verified (rather than verified without that node)."""


class PromelaCompiler:
    def __init__(self, actions: list[str], logger: logging.Logger):
        # every element of the schema's ActionGroup is a task in the model
        self.actions: set[str] = set(actions)
        self.promela_template: str = PROMELA_TYPES.format(actions=", ".join(actions))
        self.logger: logging.Logger = logger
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
        self.globals_used = []

        task_sequence: etree._Element = self.root.find("BehaviorTree").find("Sequence")

        self._define_tree(task_sequence, task_defs, execution_calls)

        # Concatenate task definitions and execution calls
        promela_code += "\n"
        promela_code += "".join(task_defs)
        promela_code += "\n"
        promela_code += self.get_globals()
        # no `atomic`: the LTL may order goals, so SPIN must see each task's step
        promela_code += "\ninit {\n    {\n"
        promela_code += "".join(execution_calls)
        promela_code += "\n    }\n}"

        return promela_code

    def get_globals(self) -> str:
        return "".join([f"int {g};\n" for g in self.globals_used])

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
            elif t.tag in self.actions:
                if t.get("name") is not None:
                    task_defs.append("Task " + t.get("name") + ";\n")
                    execution_calls.append(
                        indent + t.get("name") + ".action.actionType = " + t.tag + ";\n"
                    )
                # we assume its a Condition
            elif t.tag == ControlTags.IfThenElse:
                self._define_if_then_else(t, task_defs, execution_calls, indent)
            elif t.tag == DecoratorTags.AlwaysSuccess:
                # a Fallback's last resort; the model already continues when
                # no branch is taken (`:: else -> skip`), so it adds nothing
                continue
            elif t.tag in ConditionalTags.__dict__.values():
                # the branch guard of the enclosing Fallback, which has already
                # written `if` and `:: `; the select goes in front of them
                select, guard = self._condition(t)
                execution_calls.insert(-2, indent[:-4] + select)
                execution_calls.append(guard)
            else:
                raise PromelaCompileError(
                    f"<{t.tag}> cannot be formally verified: the Promela model "
                    "has no translation for it. Use only the robot's actions, "
                    "conditions, Sequence, ReactiveSequence, Fallback, "
                    "IfThenElse, RetryUntilSuccessful and AlwaysSuccess."
                )

    def _condition(self, t: etree._Element) -> tuple[str, str]:
        """A condition's `select`, which lets SPIN try every outcome, and its
        guard. The schema makes the attributes read here required."""
        if t.tag == ConditionalTags.AssertTrue:
            var: str = t.get("result")[1:-1]
            select: str = f"select ({var} : 0..1);\n\n"
            guard: str = f"{var} == 1 ->\n"
        else:
            var = t.get("value")[1:-1]
            threshold: str = t.get("threshold")
            comp: str = self.xml_comp_to_promela[t.get("comp")]
            low, high = int(threshold) - 1, int(threshold) + 1
            select = f"select ({var} : {low}..{high});\n\n"
            guard = f"{var} {comp} {threshold} ->\n"
        self.globals_used.append(var)
        return select, guard

    def _define_if_then_else(
        self,
        node: etree._Element,
        task_defs: list[str],
        execution_calls: list[str],
        indent: str,
    ) -> None:
        """IfThenElse: a condition, then the Sequence to run if it holds and
        the Sequence to run if it does not (the order the schema requires)."""
        children = list(node)
        if (
            len(children) != 3
            or children[0].tag not in ConditionalTags.__dict__.values()
            or any(c.tag != ControlTags.Sequence for c in children[1:])
        ):
            raise PromelaCompileError(
                "<IfThenElse> must hold one condition, then two <Sequence> "
                "elements: the one to run if the condition holds, then the "
                "one to run if it does not."
            )
        condition, then_branch, else_branch = children
        select, guard = self._condition(condition)
        execution_calls.append(indent + select)
        execution_calls.append(indent + "if\n")
        execution_calls.append(indent + ":: " + guard)
        self._define_tree(then_branch, task_defs, execution_calls, indent + "    ")
        execution_calls.append(indent + ":: else ->\n")
        self._define_tree(else_branch, task_defs, execution_calls, indent + "    ")
        execution_calls.append(indent + "fi\n")


def main():
    logger: logging.Logger = logging.getLogger(__name__)
    logging.basicConfig(level=logging.DEBUG)

    from gpt_mission_planner.utils.xml_utils import schema_actions

    # usage: promela_compiler.py <mission.xml> <schema.xsd>
    pc: PromelaCompiler = PromelaCompiler(schema_actions([sys.argv[2]]), logger)
    with open(sys.argv[1]) as fp:
        xml: str = fp.read()

    pc.init_xml_tree(xml)
    logger.info(pc.parse_code())


if __name__ == "__main__":
    main()
