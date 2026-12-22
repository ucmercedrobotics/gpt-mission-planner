# Adding a robot

The planner learns what a robot can do from files, so adding a robot needs no code changes:

| File | What it holds |
| --- | --- |
| `schemas/<robot>.xsd` | The actions the robot can do, and their parameters. |
| `context/<robot>.txt` | Optional. What the LLM should know about the robot or its site. |
| `gmp.yaml` | Your configuration. It tells the planner to use the two files above. |

Put them in the repository root if you use Docker, or in the folder where you run `gmp` if you
use the Python package. `make prod` mounts them into the container, so a change takes effect at
the next `make prod`, without rebuilding the image.

[examples/minimal_robot/](../examples/minimal_robot/) has all three files for a small fetch robot.

## 1. Try the example

With Docker, from the repository root (this replaces your `gmp.yaml`, if you have one):

```bash
cp -r examples/minimal_robot/gmp.yaml examples/minimal_robot/schemas examples/minimal_robot/context .
make prod
```

With the Python package:

```bash
cd examples/minimal_robot
gmp serve
```

Open http://localhost:8002. `minimal_robot` is selected as the schema. Ask
"Go to the kitchen. If there is a cup, bring it to the table." The planner should produce a mission
like [mission.xml](../examples/minimal_robot/mission.xml). To see what a robot would receive, run
`make server` as described in the [quick start](../README.md#quick-start).

## 2. Write the schema

Copy [minimal_robot.xsd](../examples/minimal_robot/schemas/minimal_robot.xsd) to
`schemas/<robot>.xsd` and change two parts:

- **`ActionGroup`**: one element for each BehaviorTree.CPP node that your robot implements, with the
  same name.
- **The action types** at the end of the file: one attribute for each parameter of the node. Every
  action has a `name` attribute, which the planner uses to tell tasks apart. An action that reports
  a result writes it to a blackboard entry, like `found="{cup_found}"` in `DetectObject`. The
  conditions `CheckValue` and `AssertTrue` can then test that entry.

Leave the rest of the file as it is. The planner and the verifier rely on the root element, the
condition group and the control nodes. Formal verification supports `Sequence`,
`ReactiveSequence`, `Fallback`, `IfThenElse`, `RetryUntilSuccessful` and `AlwaysSuccess`. If a
schema allows any other control node, verification rejects the missions that use it.

## 3. Write the context (optional)

The context is plain text that is added to every request. Use it for what the schema cannot say,
such as the names of places, units, or rules like "pick up one object at a time". See
[minimal_robot.txt](../examples/minimal_robot/context/minimal_robot.txt). Keep it short.

## 4. Configure the planner

If you do not have a `gmp.yaml` yet, copy the default configuration:

```bash
cp src/gpt_mission_planner/config/localhost.yaml gmp.yaml
```

Then change the two keys that name your robot's files, and remove `site`:

```yaml
mission:
  schema_paths:
    - "schemas/<robot>.xsd"
  context_files:
    - "context/<robot>.txt"   # or [] for no context
  # site: ...                 # remove it: the default is the orchard demo
```

`site` selects a site plugin, which tells the planner about the place where the robots work. The
default configuration uses the orchard plugin. Without a site, the planner plans from the schema
and the context alone, and the web interface shows no map. To describe a new kind of site to the
planner, see [adding_a_site.md](adding_a_site.md).

The example's [gmp.yaml](../examples/minimal_robot/gmp.yaml) is the default configuration with
only these keys changed. To choose the language models, see
[Models and API keys](../README.md#models-and-api-keys). Every other option is described in the
[configuration reference](../src/gpt_mission_planner/config/README.md).

## 5. Connect the robot

The planner sends each mission over TCP to the address in `network.tcp`. The robot listens on that
port and runs the behavior tree it receives. [robot_contract.md](robot_contract.md) describes the
message format and the acknowledgement. To use the robot in a fleet, register it with the
schema name `<robot>`, and the planner uses `schemas/<robot>.xsd` for it.

## What formal verification checks

When `planner.validation.ltl_enabled` is `true` (the default), the planner turns the request into
goals in linear temporal logic (LTL), compiles each single-robot mission into a model for the
[SPIN](https://spinroot.com) model checker, and checks the model against the goals. For example,
it checks that the right tasks run, under the right conditions and in the right order, and that
forbidden tasks never run. Missions that fail go back to the LLM with the reason.

The model assumes that every action succeeds, so a `Fallback` or `IfThenElse` takes a branch only
because of its conditions. Verification shows that the plan is correct when the robot does what
it is told; it does not test what happens when an action fails. Fleet missions are not verified.
