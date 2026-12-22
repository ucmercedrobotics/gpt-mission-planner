# GPT-Powered Robot Mission Planner
[![CI](https://github.com/ucmercedrobotics/gpt-mission-planner/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ucmercedrobotics/gpt-mission-planner/actions/workflows/ci.yml)
[![github](https://img.shields.io/badge/GitHub-ucmercedrobotics-181717.svg?style=flat&logo=github)](https://github.com/ucmercedrobotics)
[![website](https://img.shields.io/badge/Website-UCMRobotics-5087B2.svg?style=flat&logo=telegram)](https://robotics.ucmerced.edu/)
[![python](https://img.shields.io/badge/Python-3.11-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org)
[![pre-commits](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit&logoColor=white)](https://github.com/pre-commit/pre-commit)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)
<!-- [![Checked with mypy](http://www.mypy-lang.org/static/mypy_badge.svg)](http://mypy-lang.org/) -->
<!-- TODO: work to enable pydocstyle -->
<!-- [![pydocstyle](https://img.shields.io/badge/pydocstyle-enabled-AD4CD3)](http://www.pydocstyle.org/en/stable/) -->

GPT Mission Planner turns natural-language requests into
[BehaviorTree.CPP](https://www.behaviortree.dev/) missions for ROS 2 robots. Before it sends a
mission, it checks the XML against the robot's XSD schema of action primitives.
It can also verify each mission formally (LTL, checked with SPIN and Spot), and it can divide one
request across a fleet of robots that register with it.
The planner runs in one Docker container, with a web interface and a command-line interface, and
uses cloud LLMs or a local OpenAI-compatible model server.
It is for operators who want to give a robot a mission in plain language; for integrators who
connect ROS 2 robots to it; and for researchers who study LLM-based mission planning.

The core is robot-agnostic: it learns what a robot can do from the robot's schema, and it needs no
knowledge of the place the robot works in. Knowledge of a kind of site is a **site plugin**. The
planner ships one, the orchard plugin used in our field deployments: from a GPS polygon of the
orchard it derives trees, rows and aisles for the LLM and the robot, splits fleet missions by
aisle, and draws the orchard on a map in the web interface. The default configuration is this
orchard demo. Without a site, the planner plans from the robot schemas alone (see
[examples/minimal_robot/](examples/minimal_robot/)), and other kinds of site can be added as plugins
([docs/adding_a_site.md](docs/adding_a_site.md)).

https://github.com/user-attachments/assets/cd18a3b1-1cd3-48e9-ae74-825cca88b508

## Requirements

Planner host:

- Docker, on Linux (amd64 or arm64) or macOS. Everything else runs in the container.
  Without Docker, Python 3.10 or later (see [Installation](#installation)).
- One of:
  - an API key for any LLM provider that [LiteLLM](https://docs.litellm.ai/docs/providers)
    supports, for example OpenAI, Anthropic or Google, or
  - a local OpenAI-compatible model server, for example [vLLM](https://docs.vllm.ai/).

  The planner does not require a specific provider. The default configuration uses OpenAI and
  Anthropic; to use other models, see [Models and API keys](#models-and-api-keys).
- Optional: Python 3.10 or later on the host, to run the mock robot in
  [scripts/mock_robot.py](scripts/mock_robot.py) (standard library only).

Robot side:

- A BehaviorTree.CPP receiver that accepts the planner's TCP frames and, for fleet use, registers
  with the planner. See [docs/robot_contract.md](docs/robot_contract.md).
- BehaviorTree.CPP nodes for the action primitives in the robot's schema. The schemas are in the
  [gpt-mission-planner-schemas](https://github.com/ucmercedrobotics/gpt-mission-planner-schemas)
  repository, included here as a submodule at `src/gpt_mission_planner/schemas/` and shipped
  with the Python package.

## Installation

Clone the repository with its submodules:

```bash
git clone --recurse-submodules https://github.com/ucmercedrobotics/gpt-mission-planner.git
cd gpt-mission-planner
```

If you cloned before v1.1, run `git submodule sync && git submodule update --init` once, because
the schemas submodule moved to `src/gpt_mission_planner/schemas/`.

The recommended way to run the planner is the Docker image, which includes the formal
verification tools. Get it in one of these two ways.

**Published image (recommended).** The image is published as
`ghcr.io/ucmercedrobotics/gpt-mission-planner` for amd64 and arm64, and it is built with formal
verification. This README describes release `v1.1.0`. The `make` targets use the `latest` tag, so
pull the release and tag it:

```bash
docker pull ghcr.io/ucmercedrobotics/gpt-mission-planner:v1.1.0
docker tag ghcr.io/ucmercedrobotics/gpt-mission-planner:v1.1.0 ghcr.io/ucmercedrobotics/gpt-mission-planner:latest
```

**Local build.**

```bash
make build-image   # with SPIN and Spot (Spot is compiled from source, which is slow)
```

**Without Docker.** The planner is also a standard Python package (`pyproject.toml`), for Python 3.10
or newer:

```bash
python -m pip install .            # or: pip install -e ".[dev]" for development
```

This installs the `gmp` command, which replaces the `make` targets:

| Docker | Python package | What it does |
| --- | --- | --- |
| `make prod` | `gmp serve` | Start the web interface |
| `make run` | `gmp run` | Start the command-line interface |

Add `.[speech]` for voice requests in the web app. Formal verification also needs the
[SPIN](https://spinroot.com) model checker on `PATH` and the [Spot](https://spot.lre.epita.fr)
Python bindings (for example `conda install -c conda-forge spot`). These are not on PyPI. Without
them, set `planner.validation.ltl_enabled: false`. The planner refuses to start if verification is
on and the tools are missing. The Docker image has both.

### Models and API keys

The planner does not depend on a specific provider. It calls models through
[LiteLLM](https://docs.litellm.ai/docs/providers), so each model in the configuration can come from
any provider that LiteLLM supports, or from a local server. The configuration chooses the models,
and a `.env` file in the repository root holds the keys for those models only.

The default configuration ([localhost.yaml](src/gpt_mission_planner/config/localhost.yaml)) is one
example. It uses OpenAI for the mission and Anthropic for LTL generation and the arbiter, so its
`.env` is:

```bash
OPENAI_API_KEY=<my_token_here>
ANTHROPIC_API_KEY=<my_token_here>
```

With verification off (`planner.validation.ltl_enabled: false`), only the OpenAI key is needed. If
a key is missing, the planner names it when it starts.

To change the configuration, copy it to `gmp.yaml` in the repository root and edit the copy:

```bash
cp src/gpt_mission_planner/config/localhost.yaml gmp.yaml
```

The planner uses `gmp.yaml` instead of the default when it exists, and `make prod` picks up changes
without a rebuild. Git ignores `gmp.yaml` and `.env`. For example:

- **One provider for everything:** set `llm.routing.online_model`, and set `ltl.online_model` and
  `arbiter.online_model` to `null` so that they use the same model. Then only that provider's key
  is needed.
- **Local models:** set `llm.routing.mode` to `offline` to always use `offline_model` (by default
  `gpt-oss-120b` on a vLLM server at `llm.endpoints.offline_api_base`), or to `auto` to use it
  only when the internet is unreachable. Local models need no key; `.env` can be empty.
- **Other providers:** any provider that [LiteLLM](https://docs.litellm.ai/docs/providers)
  supports works, with the model name in LiteLLM's format and the provider's key in `.env`. For
  example, with [OpenRouter](https://openrouter.ai/), use `openrouter/<model>` and
  `OPENROUTER_API_KEY`.

The [configuration reference](src/gpt_mission_planner/config/README.md) describes every option.

You can also set the speech-to-text model in `.env`, for example:

```bash
WHISPER_MODEL=small
WHISPER_DEVICE=cpu
WHISPER_COMPUTE_TYPE=int8
```

With `make bash`, `src/` is mounted from your clone and installed in editable mode, so your edits
apply without a rebuild.

## Quick start

Start the web interface:

```bash
make prod
```

Open http://localhost:8002. To use another host port, run `WEB_PORT=8080 make prod`.
`make prod` runs the container in the background. To stop it, run
`docker ps` to get the container ID, then `docker stop <container-id>`.

To see the mission that the planner delivers without a robot, open a second terminal and run:

```bash
make server
```

This listens on `172.17.0.1:12346`, the Docker bridge address on Linux, and writes everything
it receives to `test.bin`. When no robot has registered, the planner sends each mission to the
`network.tcp` address in the configuration, which is this listener. Type a request in the web
interface. Then run `strings test.bin` to see the mission XML and the site JSON (with the default
configuration, the orchard's tree map). The format is
described in [docs/robot_contract.md](docs/robot_contract.md#4-receive-a-mission). `make server`
uses the bridge address, so it works only on a Linux host.

## Example usage

This example goes from a request to the XML that a robot receives. It uses the mock robot in
[scripts/mock_robot.py](scripts/mock_robot.py) in place of a real robot. You need the `.env` keys
from [Installation](#installation), because the planner calls an LLM.

1. Start the planner (if it is not already running):

   ```bash
   make prod
   ```

2. In a second terminal, start a mock robot. It registers with the planner's discovery API on
   port 8003, listens for missions on port 12346 and prints each behavior tree that it receives.
   Stop `make server` first if it is running, because it uses the same port.

   ```bash
   python3 scripts/mock_robot.py --robot-id amiga-01 --bt-port 12346 --print-xml
   ```

3. Confirm that the planner sees the robot:

   ```bash
   curl -s http://localhost:8003/robots | python3 -m json.tool
   ```

   The response lists `amiga-01` with `"liveness": "online"` and `"eligible": true`.

4. Open http://localhost:8002. In the settings, keep **Target** at **Auto (discovered fleet)**
   and the default site layout (an orchard). Enter this request in **Mission prompt** and send it:

   ```text
   Can you please visit Tree 1 and Tree 4, but don't approach them?
   ```

5. The planner generates the mission, validates it against `schemas/amiga_btcpp.xsd` and sends it
   to `amiga-01`. The mock robot logs the frames and the behavior tree, then sends an
   acknowledgement (shortened here; the mission ID and sizes are different on each run):

   ```text
   [amiga-01] INFO Frame 1: behavior tree, ... bytes
   [amiga-01] INFO Frame 2: ... bytes, keys: aisle_entrances, aisle_to_entrance_indices, traversal_axis, trees
   [amiga-01] INFO --- mission ... ---
   [amiga-01] INFO   for robot:  amiga-01
   [amiga-01] INFO   behavior tree:
   <root BTCPP_format="4" ...>
   ...
   [amiga-01] INFO Ack sent: {'accepted': True, 'robot_id': 'amiga-01', ...}
   ```

   The web interface shows the same XML and, because the orchard plugin has a map, the trees that
   the mission visits.
   [examples/orchard_demo/multirow_navigation.xml](examples/orchard_demo/multirow_navigation.xml)
   is a mission for this request:

   ```xml
   <root BTCPP_format="4" schema_location="schemas/amiga_btcpp.xsd">
     <Mission>Can you please visit Tree 1 and Tree 4, but don't approach them?</Mission>
     <BehaviorTree ID="VisitTree1AndTree4">
       <Sequence>
         <MoveToAisleHead name="EnterColumn1" action_name="move_to_aisle_head" id="1" />
         <MoveToTreeID name="VisitTree1" action_name="follow_tree_id_waypoint" id="1" approach_tree="false" />
         <MoveToAisleHead name="ExitColumn1" action_name="move_to_aisle_head" id="1" />
         <MoveToAisleHead name="EnterColumn4" action_name="move_to_aisle_head" id="4" />
         <MoveToTreeID name="VisitTree4" action_name="follow_tree_id_waypoint" id="4" approach_tree="false" />
       </Sequence>
     </BehaviorTree>
   </root>
   ```

   The LLM output can be different from this file, but it must pass validation against the same
   schema. The other files in [examples/orchard_demo/](examples/orchard_demo/) are missions for
   other requests. When **Save entire mission to logs** is on, the planner also saves the request
   and the mission in `logs/missions/`.

6. Stop the mock robot with Ctrl-C. It deregisters from the planner.

To try more than one robot, start a second mock robot with `--robot-id amiga-02 --bt-port 12347`,
and ask for a mission that covers the whole orchard. The planner divides it between the two.

More example requests:

![Explicit queries](docs/images/explicit.png)

![Implict queries](docs/images/implicit.png)

![Farmer queries](docs/images/farmer.png)

## Command-line interface

The command-line interface runs in the container. Open a shell in it:

```bash
make bash
```

`make bash` mounts `src/`, `scripts/`, `examples/`, `test/` and `logs/` from your clone, installs
the package in editable mode, and reads
`.env`. In the container, run the planner with the default configuration:

```bash
make run
```

Or select a configuration file:

```bash
CONFIG=src/gpt_mission_planner/config/kinova.yaml make run   # or: gmp run --config <file>
```

The planner asks for a request (`Enter the specifications for your mission plan:`), generates
the mission and sends it to the registered robots or to the `network.tcp` address.

In the same shell, `make webapp` starts the web interface on port 8002 with the configuration
files from your clone. `make prod` uses the files that are built into the image. Both use your
`gmp.yaml`.

## Configuration and documentation

- [docs/adding_a_robot.md](docs/adding_a_robot.md) shows how to use the planner with your own
  robot, starting from the example in [examples/minimal_robot/](examples/minimal_robot/).
- [src/gpt_mission_planner/config/README.md](src/gpt_mission_planner/config/README.md) describes the configuration files and every option,
  including model routing (`online`, `offline` or `auto`) and local model servers.
- [docs/adding_a_site.md](docs/adding_a_site.md) shows how to teach the planner about a new kind
  of site (a warehouse, a building) with a site plugin, using the orchard plugin as the example.
- [docs/robot_contract.md](docs/robot_contract.md) describes what a robot must implement:
  registration, heartbeats, the TCP mission format and the acknowledgement.
- [gpt-mission-planner-schemas](https://github.com/ucmercedrobotics/gpt-mission-planner-schemas)
  contains the action-primitive schema (XSD) for each robot.

The web server ([server.py](src/gpt_mission_planner/server.py)) and the command-line interface
([cli.py](src/gpt_mission_planner/cli.py)) both call the `MissionPlanner` core in
[mission_planner.py](src/gpt_mission_planner/mission_planner.py). Site-specific logic is in
[sites/](src/gpt_mission_planner/sites/): the plugin interface and the orchard plugin.

**Fleet discovery.** When `fleet.enabled` is `true` (as in the default configuration), robots
register with the planner on port 8003 and send heartbeats. The planner divides each mission across
the robots that are online and idle, using the schema that each robot reports. When no robot is
registered, the planner sends missions to the single `network.tcp` address. Formal verification
applies only to these single-robot missions; the planner skips it for fleet missions. See
[docs/robot_contract.md](docs/robot_contract.md) and its reference implementation,
[scripts/mock_robot.py](scripts/mock_robot.py).

## Running the tests

With the package installed with its `dev` extra (`pip install -e ".[dev]"`), or in the container
(`make bash`):

```bash
python -m pytest -v
```

Without SPIN and Spot, the tests that need them are skipped.

The tests do not call an LLM, so they do not need API keys. `make bash` reads `.env`, so the file
must exist, but it can be empty. CI runs the same tests on each push and pull request to `main`
(see the CI badge at the top of this file).

## Contributing and support

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to report a bug, ask a question, set up a
development environment and send a pull request. Report problems and ask questions in the
[issue tracker](https://github.com/ucmercedrobotics/gpt-mission-planner/issues).

## License

This project is licensed under the Apache License 2.0. See [LICENSE](LICENSE).

## Citation

If you use this software, please cite:

<!-- [JOSS paper BibTeX; after acceptance.] -->

```latex
@INPROCEEDINGS{zuzuarreguiICRA2025,
  author={Zuzuárregui, Marcos Abel and Carpin, Stefano},
  booktitle={2025 IEEE International Conference on Robotics and Automation (ICRA)},
  title={Leveraging LLMs for Mission Planning in Precision Agriculture},
  year={2025},
  pages={7146-7152},
  keywords={Precision agriculture;Large language models;Natural languages;Data collection;Routing;Chatbots;Libraries;Cognition;Planning;Standards},
  doi={10.1109/ICRA55743.2025.11128633}
  }
```

For the formal verification extension, please cite:
```latex
@INPROCEEDINGS{zuzuarreguiICRA2026,
  author={Zuzuárregui, Marcos Abel and Carpin, Stefano},
  booktitle={2026 IEEE International Conference on Robotics and Automation (ICRA)},
  title={As You Wish: Mission Planning with Formal Verification using LLMs in Precision Agriculture},
  year={2026},
  pages={1282-1289},
  keywords={Planning;Large language models;Modeling;Robots;XML;Trees (botanical);Vegetation;Printing;Spinning;Radio access networks},
  doi={10.1109/ICRA57385.2026.11697380}
  }
```

## Publications that use the planner

- M. A. Zuzuárregui and S. Carpin, "Leveraging LLMs for Mission Planning in Precision
  Agriculture," in *Proceedings of the IEEE International Conference on Robotics and
  Automation (ICRA)*, 2025, pp. 7146–7152. doi:10.1109/ICRA55743.2025.11128633.
  Release: `icra-2025`.
- M. A. Zuzuárregui et al., "One for All: LLM-Based Heterogeneous Mission Planning in
  Precision Agriculture," in *Proceedings of the IFAC Conference on Sensing, Control and
  Automation Technologies for Agriculture*, 2025. Release: `ifac-2025`.
- M. A. Zuzuárregui and S. Carpin, "As You Wish: Mission Planning with Formal Verification
  Using LLMs in Precision Agriculture," in *Proceedings of the IEEE International
  Conference on Robotics and Automation (ICRA)*, 2026, pp. 1282–1289.
  doi:10.1109/ICRA57385.2026.11697380. Release: `icra-2026`.
- M. A. Zuzuárregui, A. Abedi, R. Ehsani, and S. Carpin, "An End-to-End Software
  Architecture Integrating Natural Language Mission Planning and Behavior Trees for
  Precision Agriculture," *IEEE Transactions on Field Robotics*, vol. 3, pp. 899–918,
  2026. doi:10.1109/TFR.2026.3736546. Release: `tfr-2026`.
