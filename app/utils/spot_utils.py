import random
import re
from dataclasses import dataclass, field

from lxml import etree


def regex_spin_to_spot(expression: str) -> str:
    # --- Step 1: Strip 'ltl <label> {' and trailing '}' ---
    expression = expression.strip()
    expression = re.sub(r"^ltl\s+\w+\s*{", "", expression).strip()
    expression = re.sub(r"}\s*$", "", expression).strip()

    return expression


def add_init_state(expression: str) -> str:
    # --- Step 1: Strip 'ltl <label> {' and trailing '}' ---
    expression = expression.strip()
    expression = re.sub(r"^ltl\s+\w+\s*{", "", expression).strip()
    expression = re.sub(r"}\s*$", "", expression).strip()

    expression = f"init && X ({expression})"

    return "ltl mission { " + expression + " }"


def init_state_macro(macros: str) -> str:
    # ensure that the initial state is defined in the LTL macros
    updated_macros: str = ""
    if "#define init" not in macros:
        match = re.search(r"\(.*?==", macros)
        if match is not None:
            first_line = match.group(0)
            init_macro = "#define init " + first_line + " 0)\n"
            updated_macros = init_macro + macros
    return updated_macros


def generate_accepting_run_string(aut) -> str:
    import spot

    curr = aut.get_init_state_number()
    path = []
    while not aut.state_is_accepting(curr):
        edges = [e for e in aut.out(curr)]

        next = curr
        while next == curr:
            sel_e = random.choice(edges)
            next = sel_e.dst

        # move
        curr = next

        path.append(spot.bdd_format_formula(aut.get_dict(), sel_e.cond))

    return " ".join(path)


# a task the macro checks: `<task>.action.actionType == <ActionType>`
ACTION_TERM = re.compile(r"\b([A-Za-z_]\w*)\.action\.actionType\s*==\s*(\w+)")


def normalize_name(name: str) -> str:
    """Lowercase and keep only letters and digits: SampleTree12 == sample_tree_12."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def xml_tasks(xml: str) -> list[tuple[str, str]]:
    """(name, action type) of every named leaf task in the behavior tree."""
    root = etree.fromstring(xml)
    bt = root.find("BehaviorTree")
    if bt is None:
        return []
    return [
        (el.get("name"), el.tag)
        for el in bt.iter()
        if isinstance(el.tag, str) and len(el) == 0 and el.get("name")
    ]


def xml_control_nodes(xml: str) -> dict[str, str]:
    """Normalized name -> tag of every named node that has children (not a task)."""
    root = etree.fromstring(xml)
    bt = root.find("BehaviorTree")
    if bt is None:
        return {}
    return {
        normalize_name(el.get("name")): el.tag
        for el in bt.iter()
        if isinstance(el.tag, str) and len(el) > 0 and el.get("name")
    }


def duplicate_task_names(xml: str) -> list[str]:
    """Task names that appear more than once, compared after normalization."""
    seen: dict[str, str] = {}
    duplicates: list[str] = []
    for name, _ in xml_tasks(xml):
        key = normalize_name(name)
        if key in seen and seen[key] not in duplicates:
            duplicates.append(seen[key])
        seen.setdefault(key, name)
    return duplicates


@dataclass
class MacroMatch:
    macros: str = ""
    # the LTL, with macros renamed where they collided with a task name
    ltl: str = ""
    # XML names of the tasks the LTL refers to, in order of first mention
    goal_tasks: list[str] = field(default_factory=list)
    # goal names with no task of that name in the XML
    missing: list[str] = field(default_factory=list)
    # (goal name, expected action type, action type in the XML)
    wrong_type: list[tuple[str, str, str]] = field(default_factory=list)
    # goal names that match more than one task in the XML
    ambiguous: list[str] = field(default_factory=list)
    # (goal name, tag) for goal names that sit on a control node, not a task
    on_control: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (
            self.missing or self.wrong_type or self.ambiguous or self.on_control
        )

    def feedback(self) -> str:
        """Message for the XML agent when the match fails."""
        lines = [
            "The formal specification of this request names goal tasks that your XML "
            "does not provide. Regenerate the XML so that each goal below is one task "
            "with exactly that name and action type."
        ]
        for name in self.missing:
            lines.append(f"- No task is named '{name}'.")
        for name, tag in self.on_control:
            lines.append(
                f"- '{name}' is the name of a {tag}, which is a control node, not a "
                "task. Put the name on the task that does the goal."
            )
        for name, expected, actual in self.wrong_type:
            lines.append(
                f"- The task named '{name}' is a {actual}, but it must be a {expected}."
            )
        for name in self.ambiguous:
            lines.append(
                f"- More than one task is named '{name}'. Names must be unique."
            )
        return "\n".join(lines)


def only_forbidden(macro_name: str, ltl: str) -> bool:
    """True if the LTL uses this macro only as `[] !macro`."""
    uses = len(re.findall(rf"\b{re.escape(macro_name)}\b", ltl))
    forbidden = len(re.findall(rf"\[\]\s*!\s*{re.escape(macro_name)}\b", ltl))
    return uses > 0 and uses == forbidden


def match_macros(
    macros: str, xml: str, globals_str: str = "", ltl: str = ""
) -> MacroMatch:
    """Point each LTL macro at the XML task of the same name.

    Action macros (`#define g (g.action.actionType == T)`) are matched by name,
    after normalization, and their task variable is replaced by the XML task's
    name, so the macro reads the Promela variable of that task. The task must
    have the action type the macro states.

    A macro that the LTL uses only as `[] !macro` (something the request
    forbids) may have no task: a correct plan does not contain it. It becomes
    `(0)`, never true, and is not a goal task.

    SPIN cannot read a macro whose name is also a task variable
    (`#define g (g.action...)`), so such a macro is renamed `g_done`, in the
    macros and in the LTL.

    Condition macros (global-variable comparisons) keep the positional
    renaming: the n-th condition macro gets the n-th global of the model.
    """
    by_name: dict[str, list[tuple[str, str]]] = {}
    for name, tag in xml_tasks(xml):
        by_name.setdefault(normalize_name(name), []).append((name, tag))

    globals_vars = re.findall(r"int\s+(\w+);", globals_str)
    global_index = 0
    forbidden_only = False
    control_nodes = xml_control_nodes(xml)
    result = MacroMatch()

    def _match(term: re.Match) -> str:
        goal, expected = term.group(1), term.group(2)
        candidates = by_name.get(normalize_name(goal), [])
        if not candidates:
            if forbidden_only:
                return "0"
            tag = control_nodes.get(normalize_name(goal))
            if tag is not None:
                if (goal, tag) not in result.on_control:
                    result.on_control.append((goal, tag))
                return term.group(0)
            if goal not in result.missing:
                result.missing.append(goal)
            return term.group(0)
        if len(candidates) > 1:
            if goal not in result.ambiguous:
                result.ambiguous.append(goal)
            return term.group(0)
        name, actual = candidates[0]
        if actual != expected:
            result.wrong_type.append((goal, expected, actual))
            return term.group(0)
        if name not in result.goal_tasks:
            result.goal_tasks.append(name)
        return term.group(0).replace(goal, name, 1)

    lines = []
    for line in (l.strip() for l in macros.strip().split("\n")):
        if not line:
            continue
        paren = re.search(r"\(([^)]+)\)", line)
        if paren and ACTION_TERM.search(paren.group(1)):
            name = re.match(r"#define\s+(\w+)", line)
            forbidden_only = bool(name) and only_forbidden(name.group(1), ltl)
            line = ACTION_TERM.sub(_match, line)
        elif paren and re.search(r"[<>]=?", paren.group(1)):
            # condition macro: replace its variable with the next global
            var = re.search(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\b", paren.group(1))
            if var and global_index < len(globals_vars):
                line = line.replace(var.group(1), globals_vars[global_index])
                global_index += 1
        lines.append(line)

    # rename macros that collide with a task variable, in macros and LTL
    task_names = {name for names in by_name.values() for name, _ in names}
    defined = set(re.findall(r"#define\s+(\w+)", "\n".join(lines)))
    for old in sorted(defined & task_names):
        new = f"{old}_done"
        while new in defined or new in task_names:
            new += "_"
        defined.add(new)
        lines = [re.sub(rf"^#define\s+{old}\b", f"#define {new}", l) for l in lines]
        ltl = re.sub(rf"\b{re.escape(old)}\b", new, ltl)

    result.macros = "\n".join(lines)
    result.ltl = ltl
    return result
