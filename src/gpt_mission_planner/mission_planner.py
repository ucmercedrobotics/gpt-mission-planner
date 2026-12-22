import json
import logging
import os
import socket
from dataclasses import dataclass
from typing import Tuple, Any, Optional

from gpt_mission_planner.gpt_interface import LLMInterface
from gpt_mission_planner.utils.os_utils import (
    execute_shell_cmd,
    read_file,
    require_verification_tools,
    write_out_file,
    write_out_binary_file,
)
from gpt_mission_planner.utils.xml_utils import (
    parse_code,
    validate_any,
    schema_actions,
)
from gpt_mission_planner.utils.spot_utils import duplicate_task_names
from gpt_mission_planner.utils.log_utils import block
from gpt_mission_planner.sites.base import Site
from gpt_mission_planner.fleet.schema_index import schema_path

INTERNET_CHECK_HOST: str = "1.1.1.1"
INTERNET_CHECK_PORT: int = 53
INTERNET_CHECK_TIMEOUT: float = 1.5


@dataclass
class ModelRoutingConfig:
    model: str
    api_base: str | None = None
    auto_model_toggle: bool = False
    local_model: str | None = None
    local_api_base: str | None = None
    # optional LTL generation and arbiter overrides; fall back to model/local_model
    ltl_model: str | None = None
    ltl_local_model: str | None = None
    arbiter_model: str | None = None
    arbiter_local_model: str | None = None

    @classmethod
    def from_config(
        cls,
        routing_cfg: dict[str, Any],
        endpoints_cfg: dict[str, Any],
        logger: logging.Logger,
    ) -> "ModelRoutingConfig":
        routing_mode = str(routing_cfg.get("mode", "online")).lower()
        online_model = str(routing_cfg["online_model"])
        offline_model = routing_cfg.get("offline_model")
        online_api_base = endpoints_cfg.get("online_api_base")
        offline_api_base = endpoints_cfg.get("offline_api_base")
        ltl_cfg: dict[str, Any] = routing_cfg.get("ltl") or {}
        ltl_online_model = ltl_cfg.get("online_model")
        ltl_offline_model = ltl_cfg.get("offline_model")
        arbiter_cfg: dict[str, Any] = routing_cfg.get("arbiter") or {}
        arbiter_online_model = arbiter_cfg.get("online_model")
        arbiter_offline_model = arbiter_cfg.get("offline_model")

        if routing_mode == "auto":
            return cls(
                model=online_model,
                api_base=online_api_base,
                auto_model_toggle=True,
                local_model=offline_model,
                local_api_base=offline_api_base,
                ltl_model=ltl_online_model,
                ltl_local_model=ltl_offline_model,
                arbiter_model=arbiter_online_model,
                arbiter_local_model=arbiter_offline_model,
            )
        elif routing_mode == "online":
            return cls(
                model=online_model,
                api_base=online_api_base,
                ltl_model=ltl_online_model,
                arbiter_model=arbiter_online_model,
            )
        elif routing_mode == "offline":
            if offline_model is None:
                logger.warning(
                    "llm.routing.mode=offline but no offline_model provided. Falling back to online_model."
                )
            return cls(
                model=offline_model or online_model,
                api_base=offline_api_base,
                ltl_model=ltl_offline_model,
                arbiter_model=arbiter_offline_model,
            )
        else:
            raise ValueError(
                "Invalid llm.routing.mode '%s'. Supported values: auto, online, offline"
                % routing_mode
            )


@dataclass
class MissionPlannerConfig:
    token_path: str
    schema_paths: list[str]
    lint_xml: bool
    max_retries: int
    max_tokens: int
    reasoning_effort: str
    ltl: bool
    spin_path: str
    log_directory: str
    model_routing: ModelRoutingConfig
    # human y/n approval of example runs instead of the LLM arbiter (CLI only)
    human_review: bool = False
    # number of accepting runs sampled from the automaton for review
    example_runs: int = 5
    # mission system prompt: a packaged name, or the path of a .j2 file
    system_prompt: str = "default"


class MissionPlanner:
    def __init__(
        self,
        config: MissionPlannerConfig,
        context_files: list[str],
        site: Site | None,
        logger: logging.Logger,
        context_vars: dict | None = None,
    ):
        # logger instance
        self.logger: logging.Logger = logger
        self.config: MissionPlannerConfig = config
        # set schema and context file paths
        self.schema_paths: list[str] = self.config.schema_paths
        self.lint_xml: bool = self.config.lint_xml
        # the site plugin (None: plan from the robot schemas alone); it adds
        # its own context files, before the robot's
        self.site: Site | None = site
        if site is not None:
            context_files = self._site_context_files(site, context_files)
            context_vars = {**(context_vars or {}), **site.prompt_vars()}
        self.context_files: list[str] = context_files
        self.context_vars: dict | None = context_vars
        # logging GPT output folder, make if not there
        self.log_directory: str = self.config.log_directory
        os.makedirs(self.log_directory, mode=0o777, exist_ok=True)
        # keeping track of validation status
        self.xml_valid: bool = False
        self.ltl_valid: bool = False
        # set by _lint_xml: which XSD actually accepted the most recent plan
        self.last_matched_schema: str | None = None
        # max number of times that GPT can try and fix the mission plan
        self.max_retries: int = self.config.max_retries
        # retry count, managed globally to track all failures
        self.retry: int = -1
        # verified goal spec of the last successful run() (LTL only), for the robot
        self.mission_spec: dict[str, Any] | None = None
        model_routing = self.config.model_routing
        selected_model: str = model_routing.model
        selected_api_base: str | None = model_routing.api_base
        selected_ltl_model: str = model_routing.ltl_model or selected_model
        selected_arbiter_model: str = model_routing.arbiter_model or selected_model
        if model_routing.auto_model_toggle:
            is_online = self._internet_available()
            if is_online:
                self.logger.info(
                    "Internet reachable. Using cloud model '%s'", selected_model
                )
            else:
                selected_model = model_routing.local_model or model_routing.model
                selected_api_base = (
                    model_routing.local_api_base
                    if model_routing.local_api_base is not None
                    else model_routing.api_base
                )
                selected_ltl_model = model_routing.ltl_local_model or selected_model
                selected_arbiter_model = (
                    model_routing.arbiter_local_model or selected_model
                )
                self.logger.warning(
                    "Internet unavailable. Using local model '%s'", selected_model
                )
        # init gpt interface
        self.gpt: LLMInterface = LLMInterface(
            self.logger,
            self.config.token_path,
            selected_model,
            self.config.max_tokens,
            reasoning_effort=self.config.reasoning_effort,
            context_template=self.config.system_prompt,
            api_base=selected_api_base,
            name="mission",
        )
        self.gpt.init_context(self.schema_paths, self.context_files, self.context_vars)
        # Fleet allocation gets its own session. The mission session's system
        # prompt demands a single XML code block, which models follow over a
        # user turn asking for JSON, so allocation must not run on it.
        self.allocator_gpt: LLMInterface = LLMInterface(
            self.logger,
            self.config.token_path,
            selected_model,
            self.config.max_tokens,
            reasoning_effort=self.config.reasoning_effort,
            context_template="fleet_allocator",
            api_base=selected_api_base,
            name="allocator",
        )
        self.allocator_gpt.init_context([], self.context_files, self.context_vars)
        # init Promela compiler
        self.ltl: bool = self.config.ltl
        if self.ltl:
            require_verification_tools(self.config.spin_path)
            from gpt_mission_planner.promela_compiler import PromelaCompiler

            self.aut: Any = None
            self.human_review: bool = self.config.human_review
            self.example_runs: int = self.config.example_runs
            # init LTL mission gpt interface
            if selected_ltl_model != selected_model:
                self.logger.info("Using LTL model '%s'", selected_ltl_model)
            self.pml_gpt: LLMInterface = LLMInterface(
                self.logger,
                self.config.token_path,
                selected_ltl_model,
                self.config.max_tokens,
                reasoning_effort=self.config.reasoning_effort,
                context_template="verification_agent",
                api_base=selected_api_base,
                name="ltl",
            )
            # LLM arbiter, substitute for human verification
            if not self.human_review:
                self.logger.info("Using arbiter model '%s'", selected_arbiter_model)
            self.verification_checker: LLMInterface = LLMInterface(
                self.logger,
                self.config.token_path,
                selected_arbiter_model,
                self.config.max_tokens,
                reasoning_effort=self.config.reasoning_effort,
                context_template="verification_agent",
                api_base=selected_api_base,
                name="arbiter",
            )
            # object for compiling Promela from XML
            # its action pool is read from the schemas' ActionGroup
            self.promela: PromelaCompiler = PromelaCompiler(
                schema_actions(self.schema_paths), self.logger
            )
            self._init_ltl_context()
            # this string gets generated at a later time when promela is written out
            self.promela_path: str = ""
            # spin binary location
            self.spin_path: str = self.config.spin_path
            # configure spot
            import spot

            spot.setup()

    def _internet_available(self) -> bool:
        try:
            with socket.create_connection(
                (INTERNET_CHECK_HOST, INTERNET_CHECK_PORT),
                timeout=INTERNET_CHECK_TIMEOUT,
            ):
                return True
        except OSError as exc:
            self.logger.debug(
                "Internet connectivity check failed for %s:%s - %s",
                INTERNET_CHECK_HOST,
                INTERNET_CHECK_PORT,
                exc,
            )
            return False

    def _site_context_files(self, site: Site, configured: list[str]) -> list[str]:
        """The site's context files, then the configured ones, without the files
        the site took over (configs written before it listed them itself)."""
        kept = []
        for path in configured:
            if str(path).replace("\\", "/").endswith(site.replaces_context_files or ()):
                self.logger.info(
                    "Context file %s is now part of the %s site; remove it from "
                    "mission.context_files.",
                    path,
                    site.type_name,
                )
                continue
            kept.append(path)
        return list(dict.fromkeys([*site.context_files(), *kept]))

    def site_payload(self) -> dict[str, Any] | None:
        """The site's frame-2 JSON for the robot, or None without a site."""
        return self.site.robot_payload() if self.site is not None else None

    def _capture_payload(self, xml_out: str) -> str:
        """Log the entire wire payload (XML + site JSON), not just the XML.

        Mirrors what `NetworkInterface.send_file` actually puts on the socket, so
        the capture in `self.log_directory` can be inspected/replayed with
        `scripts/bin_to_kml.py`.
        """
        chunks = [xml_out.encode("utf-8")]
        site_payload = self.site_payload()
        if site_payload:
            chunks.append(json.dumps(site_payload).encode("utf-8"))
        return write_out_binary_file(self.log_directory, chunks)

    def set_schema_paths(self, schema_paths: list[str]) -> None:
        """Re-point the session at a different set of schemas.

        Called when fleet membership changes between missions, and to plan a
        verified mission for the one robot that is online. Deduplicated,
        because two robots on the same platform must not put two copies of the
        same XSD into the prompt.
        """
        deduped = list(dict.fromkeys(schema_paths))
        if not deduped or deduped == self.schema_paths:
            return
        self.logger.info("Planning against schemas: %s", ", ".join(deduped))
        self.schema_paths = deduped
        self.gpt.init_context(self.schema_paths, self.context_files, self.context_vars)
        if self.ltl:
            # SPIN's action pool and the LTL agent follow the schemas too
            from gpt_mission_planner.promela_compiler import PromelaCompiler

            self.promela = PromelaCompiler(
                schema_actions(self.schema_paths), self.logger
            )
            self._init_ltl_context()

    def _init_ltl_context(self) -> None:
        """The LTL agent sees the schemas and the Promela types of their actions."""
        self.pml_gpt.init_context(
            self.schema_paths,
            self.context_files,
            self.context_vars,
            {"promela_template": self.promela.promela_template},
        )

    def reset(self) -> None:
        self.retry = 0
        self.xml_valid = False
        self.ltl_valid = False
        self.mission_spec = None

    def run(self, prompt: str) -> Optional[str]:
        """Plan a mission; return the XML path, or None if it did not pass every check."""
        ret: bool = False
        file_xml_out = None
        self.reset()
        # ask user for their mission plan
        xml_input: str = prompt
        ltl_input: str = prompt
        while not ret and self.retry < self.max_retries:
            self.logger.info(
                "──── Attempt %d/%d ────", self.retry + 1, self.max_retries
            )
            # first ask of XML and LTL
            if not self.xml_valid:
                try:
                    ret, xml_out = self._generate_xml(xml_input, self.lint_xml)
                except Exception as e:
                    self.logger.warning(block("XML generation raised an error", e))
                    ret = False
                    xml_input = str(e)
                    self.retry += 1
                    continue
                if not ret:
                    xml_input = xml_out
                    self.retry += 1
                    continue
                # goal tasks are found by name, by the verifier and by the robot
                duplicates = duplicate_task_names(xml_out)
                if duplicates:
                    xml_input = (
                        "Every task in the XML must have a unique name. These names "
                        "are used more than once: " + ", ".join(duplicates)
                    )
                    self.logger.warning(
                        "XML rejected: duplicate task names: %s", ", ".join(duplicates)
                    )
                    ret = False
                    self.retry += 1
                    continue
                # store file for logs
                file_xml_out = write_out_file(self.log_directory, xml_out)
                file_payload_out = self._capture_payload(xml_out)
                self.logger.debug(
                    "Saved XML to %s (payload capture: %s)",
                    file_xml_out,
                    file_payload_out,
                )
                self.xml_valid = True
            if not self.ltl_valid and self.ltl:
                try:
                    macros, ltl_out = self._generate_ltl(ltl_input)
                except Exception as e:
                    self.logger.warning(block("LTL generation raised an error", e))
                    ret = False
                    ltl_input = str(e)
                    self.retry += 1
                    continue

            # if we're formally verifying
            if self.ltl:
                from gpt_mission_planner.promela_compiler import PromelaCompileError
                from gpt_mission_planner.utils.spot_utils import match_macros

                self.logger.info("Compiling XML mission to Promela")
                # from the mission output, create an XML tree
                self.promela.init_xml_tree(xml_out)
                # generate promela string that defines mission/system
                try:
                    promela_string: str = self.promela.parse_code()
                except PromelaCompileError as e:
                    # a node the model cannot represent: the XML must change
                    xml_input = str(e)
                    self.logger.warning(block("XML cannot be verified", xml_input))
                    self.xml_valid = False
                    self.retry += 1
                    ret = False
                    continue
                # point each goal macro at the XML task of the same name
                match = match_macros(
                    macros, xml_out, self.promela.get_globals(), ltl_out
                )
                if not match.ok:
                    xml_input = match.feedback()
                    self.logger.warning(
                        block("LTL goals do not match XML tasks", xml_input)
                    )
                    self.xml_valid = False
                    self.retry += 1
                    ret = False
                    continue
                matched_macros: str = match.macros
                matched_ltl: str = match.ltl
                # the arbiter's runs must use the same macro names
                self.aut = self._convert_to_spot(matched_ltl)

                # checking syntax of LTL since promela is manually created
                ret, err = self._formal_verification(
                    promela_string, matched_macros, matched_ltl
                )
                if not ret:
                    self.retry += 1
                    self.pml_gpt.add_context(err)
                    continue
                # does Arbiter LLM or the human agree?
                ret, err = self._spot_verification(prompt, matched_macros)
                if not ret:
                    self.retry += 1
                    self.pml_gpt.add_context(
                        "A third party disagrees this is valid because: " + err
                    )
                    self.ltl_valid = False
                    continue
                self.ltl_valid = True
                # did you generate a trail file?
                ret, err = self._evaluate_spin_trail()
                if not ret:
                    xml_input = err
                    self.retry += 1
                    # we assume that if claude or human passed the ltl, it's the XML
                    self.xml_valid = False
                    continue
                self.mission_spec = {
                    "ltl_macros": matched_macros,
                    "ltl": matched_ltl.strip(),
                }
            elif ret:
                self.logger.info("XML plan accepted (formal verification disabled)")

        # clear before new query
        self.gpt.reset_context(self.gpt.initial_context_length)
        if self.ltl:
            self.pml_gpt.reset_context(self.pml_gpt.initial_context_length)

        if not ret:
            # Retries ran out before the plan passed every check (schema and,
            # with LTL enabled, SPIN + arbiter + trail). Never hand it out.
            self.logger.error(
                "Mission failed verification after %d attempts; not returning a plan.",
                self.retry,
            )
            return None

        self.logger.info(
            "Mission plan ready after %d attempt(s): %s", self.retry + 1, file_xml_out
        )
        return file_xml_out

    def run_fleet(self, prompt: str, robots: list, mission_id: str) -> Any:
        """Plan one mission across several robots.

        Allocation runs on its own session (`self.allocator_gpt`), whose
        system prompt asks for JSON; the mission session's system prompt
        demands XML, and models follow it over a user turn asking for JSON.
        Each robot's plan then runs as a sequence of turns on the mission
        session: the expensive prefix (system prompt, the deduplicated schemas,
        the site context) is already in `self.gpt` from __init__, so they are
        cheap follow-ups. Because context accumulates, each robot's turn can
        see the plans written for the robots before it, which is what keeps
        them from covering the same ground.

        A validation failure retries only that robot's turn -- one robot's bad
        plan does not throw away the fleet's work.
        """
        from gpt_mission_planner.fleet.allocator import FleetAllocator
        from gpt_mission_planner.fleet.models import FleetMissionResult, RobotPlan

        if self.ltl:
            # SPIN/Promela verification is built around a single mission plan.
            self.logger.warning(
                "Formal verification is not supported for multi-robot missions; "
                "generating fleet plans without it."
            )

        by_id = {r.robot_id: r for r in robots}
        allocator = FleetAllocator(self.logger, max_retries=self.max_retries)
        try:
            allocation = allocator.allocate(
                self.allocator_gpt, prompt, robots, self.site
            )
        finally:
            # Each mission's allocation starts from the bare system prompt.
            self.allocator_gpt.reset_context(self.allocator_gpt.initial_context_length)

        plans: list[RobotPlan] = []
        failures: dict[str, str] = {}

        for assignment in allocation.assignments:
            robot = by_id.get(assignment.robot_id)
            if robot is None:
                # allocator._check_plan already rejects unknown ids; belt and braces.
                failures[assignment.robot_id] = "Robot is no longer in the roster."
                continue

            expected_schema = schema_path(robot.schema_name)
            ok, xml_out = self._generate_for_robot(assignment, robot, expected_schema)
            if not ok:
                failures[assignment.robot_id] = xml_out
                self.logger.error(
                    block(f"Giving up on a plan for {assignment.robot_id}", xml_out)
                )
                continue

            file_xml_out = write_out_file(self.log_directory, xml_out)
            file_payload_out = self._capture_payload(xml_out)
            self.logger.debug(
                "Saved XML for %s to %s (payload capture: %s)",
                assignment.robot_id,
                file_xml_out,
                file_payload_out,
            )
            plans.append(
                RobotPlan(
                    robot_id=assignment.robot_id,
                    xml_path=file_xml_out,
                    matched_schema=self.last_matched_schema or expected_schema,
                    assignment=assignment,
                )
            )

        # clear before new query
        self.gpt.reset_context(self.gpt.initial_context_length)

        return FleetMissionResult(
            mission_id=mission_id,
            plans=plans,
            allocation=allocation,
            failures=failures,
        )

    def _generate_for_robot(
        self, assignment: Any, robot: Any, expected_schema: str
    ) -> Tuple[bool, str]:
        """Generate and validate one robot's behavior tree. Returns (ok, xml_or_error)."""
        actions = (
            ", ".join(robot.actions)
            if robot.actions
            else "every action defined in that schema"
        )
        prompt = (
            f"Now generate the behavior tree for robot '{robot.robot_id}'"
            f"{f' ({robot.name})' if robot.name else ''}.\n"
            f"This robot runs the schema at '{expected_schema}'. Use ONLY actions from that "
            f"schema and set schema_location to exactly '{expected_schema}'.\n"
            f"Actions this robot can execute: {actions}.\n"
            f"Its mission is: {assignment.sub_mission}\n"
            "Output only the XML for this one robot."
        )

        last_error = "Generation was never attempted."
        for attempt in range(self.max_retries):
            try:
                ok, xml_out = self._generate_xml(prompt, self.lint_xml, expected_schema)
            except Exception as exc:
                last_error = str(exc)
                self.logger.warning(
                    block(f"XML generation for {robot.robot_id} raised an error", exc)
                )
                prompt = last_error
                continue

            if ok:
                return True, xml_out

            # _generate_xml puts the validation error in xml_out on failure.
            last_error = xml_out
            self.logger.warning(
                "Plan for %s failed validation (attempt %d/%d), retrying",
                robot.robot_id,
                attempt + 1,
                self.max_retries,
            )
            prompt = xml_out

        return False, last_error

    def _generate_xml(
        self,
        prompt: str,
        validate: bool = True,
        expected_schema: str | None = None,
    ) -> Tuple[bool, str]:
        # generate XML mission
        self.logger.info("Generating XML mission plan")
        xml_out: str | None = self.gpt.ask_gpt(prompt, True)
        xml: str = parse_code(xml_out)
        if not validate:
            return True, xml

        ret, e = self._lint_xml(xml, expected_schema)
        if not ret:
            self.logger.warning(block("XML rejected", e))
            return False, e

        return True, xml

    def _generate_ltl(self, prompt: str) -> Tuple[str, str]:
        # use second GPT agent to generate LTL
        self.logger.info("Generating LTL specification")
        ltl_out: str | None = self.pml_gpt.ask_gpt(prompt, True)
        macros: str = parse_code(ltl_out, "promela")
        # parse out LTL statement
        ltl: str = parse_code(ltl_out, "ltl")
        self.logger.info(block("LTL", ltl.strip()))

        # fail fast on a formula Spot cannot parse; the arbiter's automaton is
        # built later, from the LTL with its macros matched to the XML
        self._convert_to_spot(ltl)

        return macros, ltl

    def _convert_to_spot(self, ltl: str) -> Any:
        import spot
        from gpt_mission_planner.utils.spot_utils import regex_spin_to_spot

        return spot.translate(regex_spin_to_spot(ltl))

    def _lint_xml(
        self, xml_out: str, expected_schema: str | None = None
    ) -> Tuple[bool, str]:
        """Validate against every schema in play, not just the declared one.

        `schema_location` is model-authored text, so it is a hint rather than
        ground truth. When `expected_schema` is given (fleet mode: the schema of
        the robot this plan was generated for), a plan that validates against
        some *other* platform's schema is treated as a failure -- the model
        planned for the wrong robot.

        Sets `self.last_matched_schema` to whichever XSD accepted the document.
        """
        ret, matched, e = validate_any(self.schema_paths, xml_out)
        self.last_matched_schema = matched

        if ret and expected_schema is not None and matched != expected_schema:
            return False, (
                f"This mission plan validates against '{matched}', but it must be written for "
                f"the robot's own platform, whose schema is '{expected_schema}'. "
                f"Regenerate it using only actions from '{expected_schema}' and set "
                f"schema_location to exactly that path."
            )

        # check if we have a valid XML
        if ret:
            self.logger.info("XML valid against %s", matched)
        else:
            e = "Error received while validating against schema: " + e

        return ret, e

    def _formal_verification(
        self, promela_string: str, macros: str, ltl_out: str
    ) -> Tuple[bool, str]:
        """Write the model with the LTL to a .pml and check that SPIN runs on it."""
        from gpt_mission_planner.utils.spot_utils import (
            init_state_macro,
            add_init_state,
        )

        self.logger.info("Running SPIN verification")
        macros = init_state_macro(macros)
        self.logger.debug(block("Promela macros", macros))
        model = promela_string + "\n" + macros + "\n" + add_init_state(ltl_out)
        self.promela_path = write_out_file(self.log_directory, model)
        cli_ret, e = execute_shell_cmd(
            [self.spin_path, "-search", "-a", "-O2", self.promela_path]
        )
        if cli_ret != 0:
            self.logger.warning(block("SPIN rejected the Promela model", e))
            return False, e
        self.logger.info("SPIN ran cleanly (model: %s)", self.promela_path)
        return True, e

    def _spot_verification(self, mission_query: str, macros: str) -> Tuple[bool, str]:
        from gpt_mission_planner.utils.spot_utils import generate_accepting_run_string

        ret: bool = False
        e: str | None = ""

        runs: list[str] = [
            generate_accepting_run_string(self.aut) for _ in range(self.example_runs)
        ]
        runs_str: str = "\n".join(runs)

        if self.human_review:
            while True:
                resp: str = (
                    input(
                        f"Here are {self.example_runs} example executions of your mission:\n"
                        + runs_str
                        + "\nNote, these are just several possible runs. \n\nType y/n."
                    )
                    .strip()
                    .lower()
                )

                if resp == "y":
                    self.logger.info("Human reviewer approved the example runs")
                    ret = True
                    break
                elif resp == "n":
                    self.logger.info(
                        "Human reviewer rejected the example runs; retrying"
                    )
                    break
        else:
            ask = (
                'Please answer this with one word: "Yes" or "No". \
                Here is a mission plan request along with examples of how this mission would be carried out. \
                In your opinion, would you say that ALL of these examples are faithful to requested mission? \
                Don\'t concern yourself with low-level details (such as task parameters), just make sure that every goal, required order and forbidden action in the request is present, and that nothing else is required. \
                Mission request: \n'
                + mission_query
                + "\nContext:\n"
                + "".join([read_file(f, self.context_vars) for f in self.context_files])
                + "\nAtomic Proposition definitions:\n"
                + macros
                + "\nExample runs:\n"
                + runs_str
            )
            self.logger.info(
                block(f"Asking arbiter to review {len(runs)} example runs", runs_str)
            )
            acceptance = self.verification_checker.ask_gpt(ask, True)
            assert isinstance(acceptance, str)

            if "yes" in acceptance.lower():
                self.logger.info("Arbiter approved the example runs")
                ret = True
            else:
                e = self.verification_checker.ask_gpt(
                    "Can you explain why you disagree?"
                )
                self.logger.warning(block("Arbiter rejected the example runs", e))

            self.verification_checker.reset_context(
                self.verification_checker.initial_context_length
            )

        self.aut.save("spot.aut", append=False)

        assert isinstance(e, str)

        return ret, e

    def _evaluate_spin_trail(self) -> Tuple[bool, str]:
        pml_file: str = self.promela_path.split("/")[-1]
        e: str = ""
        ret: bool = True

        # trail file means you failed
        if os.path.isfile(pml_file + ".trail"):
            # move trail file since the promela file gets sent to self.log_directory
            os.replace(pml_file + ".trail", self.promela_path + ".trail")
            # run trail
            cli_ret, trail_out = execute_shell_cmd(
                [self.spin_path, "-t", self.promela_path]
            )
            if cli_ret != 0:
                self.logger.error(block("Could not replay SPIN trail", trail_out))
            else:
                self.logger.warning(
                    "SPIN found a counterexample (trail: %s.trail); "
                    "regenerating XML",
                    self.promela_path,
                )
                self.logger.debug(block("SPIN trail", trail_out, max_lines=60))
            e = (
                "We converted this XML mission to Promela and ran it through SPIN. Failure occured in SPIN validation output. Generate a new XML mission: \n"
                + trail_out
            )
            ret = False

        return ret, e
