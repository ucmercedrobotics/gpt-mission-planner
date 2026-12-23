# Adding a robot

No code changes. The planner reads three files:

| File | What it holds |
| --- | --- |
| `schemas/<robot>.xsd` | The actions the robot can do, and their parameters. |
| `context/<robot>.txt` | Optional. What the LLM should know about the robot or its site. |
| `gmp.yaml` | Your configuration. It tells the planner to use the two files above. |

Location: the repository root (Docker) or the working directory of `gmp` (Python package).
`make prod` mounts them; changes apply at the next `make prod`, no rebuild.

Example for a small fetch robot: [examples/minimal_robot/](../examples/minimal_robot/).

## 1. Try the example

With Docker, from the repository root (this replaces your `gmp.yaml`, if you have one):

```bash
cp -r examples/minimal_robot/gmp.yaml examples/minimal_robot/schemas examples/minimal_robot/context .
make prod
```

With the Python package (`.env` is read from the working directory, so copy it there or export
the keys):

```bash
cp .env examples/minimal_robot/
cd examples/minimal_robot
gmp serve
```

Open http://localhost:8002 (schema: `minimal_robot`). Request:
"Go to the kitchen. If there is a cup, bring it to the table." Expected output: a mission like
[mission.xml](../examples/minimal_robot/mission.xml). To inspect what the robot receives, run the
mock robot as in the [Quick start](../README.md#quick-start).

## 2. Write the schema

Copy [minimal_robot.xsd](../examples/minimal_robot/schemas/minimal_robot.xsd) to
`schemas/<robot>.xsd` and change two parts:

- **`ActionGroup`**: one element for each BehaviorTree.CPP node that your robot implements, with the
  same name.
- **The action types** at the end of the file: one attribute for each parameter of the node. Every
  action has a `name` attribute, which the planner uses to tell tasks apart. An action that reports
  a result writes it to a blackboard entry, like `found="{cup_found}"` in `DetectObject`. The
  conditions `CheckValue` and `AssertTrue` can then test that entry.

Leave the rest unchanged: the planner and verifier rely on the root element, the condition group
and the control nodes. Verifiable control nodes: `Sequence`, `ReactiveSequence`, `Fallback`,
`IfThenElse`, `RetryUntilSuccessful`, `AlwaysSuccess`. Missions using any other control node fail
verification.

## 3. Write the context (optional)

Plain text added to every request, for what the schema cannot express: place names, units, rules
such as "pick up one object at a time". Keep it short. Example:
[minimal_robot.txt](../examples/minimal_robot/context/minimal_robot.txt).

## 4. Configure the planner

```bash
cp src/gpt_mission_planner/config/default.yaml gmp.yaml   # if you have no gmp.yaml
```

Set:

```yaml
mission:
  schema_paths:
    - "schemas/<robot>.xsd"
  context_files:
    - "context/<robot>.txt"   # or [] for no context
```

The example's [gmp.yaml](../examples/minimal_robot/gmp.yaml) is `default.yaml` with only these
keys changed. No `mission.site` means no map in the web interface; for sites see
[orchard.md](orchard.md) and [adding_a_site.md](adding_a_site.md). Models:
[Models and API keys](../README.md#models-and-api-keys). All options:
[configuration reference](../src/gpt_mission_planner/config/README.md).

## 5. Connect the robot

Missions go over TCP to `network.tcp`; the robot listens there and runs the received behavior
tree. Message format and ack: [robot_contract.md](robot_contract.md). In a fleet, register with
`schema: <robot>`; the planner uses `schemas/<robot>.xsd`.

## Formal verification

With `planner.validation.ltl_enabled: true` (default), the request becomes LTL goals, each
single-robot mission is compiled to a [SPIN](https://spinroot.com) model, and the model is checked
against the goals: required tasks run, under the right conditions, in order; forbidden tasks
never run. Failures go back to the LLM with the reason.

Limits:

- Every action is assumed to succeed; `Fallback` and `IfThenElse` branch only on conditions.
  Action failure is not checked.
- Fleet missions are not verified.
