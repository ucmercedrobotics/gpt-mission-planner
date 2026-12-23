# GPT-Powered Robot Mission Planner
[![CI](https://github.com/ucmercedrobotics/gpt-mission-planner/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ucmercedrobotics/gpt-mission-planner/actions/workflows/ci.yml)
[![github](https://img.shields.io/badge/GitHub-ucmercedrobotics-181717.svg?style=flat&logo=github)](https://github.com/ucmercedrobotics)
[![website](https://img.shields.io/badge/Website-UCMRobotics-5087B2.svg?style=flat&logo=telegram)](https://robotics.ucmerced.edu/)
[![python](https://img.shields.io/badge/Python-3.10+-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org)
[![pre-commits](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit&logoColor=white)](https://github.com/pre-commit/pre-commit)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)
<!-- [![Checked with mypy](http://www.mypy-lang.org/static/mypy_badge.svg)](http://mypy-lang.org/) -->
<!-- TODO: work to enable pydocstyle -->
<!-- [![pydocstyle](https://img.shields.io/badge/pydocstyle-enabled-AD4CD3)](http://www.pydocstyle.org/en/stable/) -->

Turns natural-language requests into [BehaviorTree.CPP](https://www.behaviortree.dev/) missions
for ROS 2 robots. Each mission is validated against the robot's XSD schema of action primitives
and, optionally, formally verified (LTL, checked with SPIN and Spot). Missions can be divided
across a fleet of robots that register with the planner. Runs in one Docker container, with a web
interface and a CLI, on cloud LLMs or a local OpenAI-compatible server.

The core is robot- and site-agnostic. Robot capabilities come from its schema; site knowledge
comes from an optional **site plugin**. The default configuration has no site. The bundled
orchard plugin is described in [docs/orchard.md](docs/orchard.md).

https://github.com/user-attachments/assets/cd18a3b1-1cd3-48e9-ae74-825cca88b508

## Requirements

Planner host:

- Docker, on Linux (amd64 or arm64) or macOS. Without Docker: Python 3.10+ (see
  [Installation](#installation)).
- An API key for any [LiteLLM](https://docs.litellm.ai/docs/providers) provider (OpenAI,
  Anthropic, Google, …), or a local OpenAI-compatible server such as [vLLM](https://docs.vllm.ai/).
  See [Models and API keys](#models-and-api-keys).
- Optional: Python 3.10+ on the host for the mock robot,
  [scripts/mock_robot.py](scripts/mock_robot.py) (standard library only).

Robot side:

- A BehaviorTree.CPP receiver that accepts the planner's TCP frames and, for fleet use, registers
  with the planner: [docs/robot_contract.md](docs/robot_contract.md).
- BehaviorTree.CPP nodes for the action primitives in the robot's schema. Schemas live in
  [gpt-mission-planner-schemas](https://github.com/ucmercedrobotics/gpt-mission-planner-schemas),
  a submodule at `src/gpt_mission_planner/schemas/`, shipped with the Python package.

## Installation

```bash
git clone --recurse-submodules https://github.com/ucmercedrobotics/gpt-mission-planner.git
cd gpt-mission-planner
```

**Published image (recommended).** `ghcr.io/ucmercedrobotics/gpt-mission-planner`, amd64 and
arm64, includes SPIN and Spot. This README describes `v1.1.0`. The `make` targets use the `latest`
tag:

```bash
docker pull ghcr.io/ucmercedrobotics/gpt-mission-planner:v1.1.0
docker tag ghcr.io/ucmercedrobotics/gpt-mission-planner:v1.1.0 ghcr.io/ucmercedrobotics/gpt-mission-planner:latest
```

**Local build.**

```bash
make build-image   # with SPIN and Spot (Spot compiles from source; slow)
```

**Python package.** Python 3.10+:

```bash
python -m pip install .            # development: pip install -e ".[dev]"
```

This installs the `gmp` command:

| Docker | Python package | Starts |
| --- | --- | --- |
| `make prod` | `gmp serve` | Web interface |
| `make run` | `gmp run` | CLI |

- `.[speech]` adds voice requests in the web app.
- Formal verification needs [SPIN](https://spinroot.com) on `PATH` and the
  [Spot](https://spot.lre.epita.fr) Python bindings (e.g. `conda install -c conda-forge spot`);
  neither is on PyPI. Without them, set `planner.validation.ltl_enabled: false`. The planner
  refuses to start if verification is on and the tools are missing.

### Models and API keys

Models are called through [LiteLLM](https://docs.litellm.ai/docs/providers). Keys go in `.env` in
the repository root. The default configuration
([default.yaml](src/gpt_mission_planner/config/default.yaml)) uses OpenAI for mission generation
and Anthropic for LTL generation and the arbiter:

```bash
OPENAI_API_KEY=<my_token_here>
ANTHROPIC_API_KEY=<my_token_here>
```

With `planner.validation.ltl_enabled: false`, only `OPENAI_API_KEY` is needed. A missing key is
named at startup.

To change the configuration, copy it to `gmp.yaml` in the repository root:

```bash
cp src/gpt_mission_planner/config/default.yaml gmp.yaml
```

`gmp.yaml` overrides the default when present. `make prod` mounts it, so re-run `make prod` to
apply changes; no rebuild needed. Git ignores `gmp.yaml` and `.env`.

- **One provider:** set `llm.routing.online_model`, and set `ltl.online_model` and
  `arbiter.online_model` to `null`. Only that provider's key is needed.
- **Local models:** `llm.routing.mode: offline` always uses `offline_model` (default
  `gpt-oss-120b` on vLLM at `llm.endpoints.offline_api_base`); `auto` uses it only when the
  internet is unreachable. No key needed; `.env` can be empty.
- **Other providers:** use LiteLLM's model format and the provider's key, e.g.
  `openrouter/<model>` with `OPENROUTER_API_KEY`.

All options: [configuration reference](src/gpt_mission_planner/config/README.md).

Speech-to-text settings, also in `.env` (defaults shown):

```bash
WHISPER_MODEL=small
WHISPER_DEVICE=cpu
WHISPER_COMPUTE_TYPE=int8
```

## Quick start

Default configuration (one robot, no site, no fleet), with the mock robot standing in for a real
one. Requires the `.env` keys above.

1. Start the planner:

   ```bash
   make prod
   ```

   Web interface: http://localhost:8002 (other port: `WEB_PORT=8080 make prod`). Stop with
   `docker stop gpt-mission-planner`.

2. In a second terminal, start a mock robot on port 12346 (`--no-register`: fleet is off by
   default):

   ```bash
   python3 scripts/mock_robot.py --bt-port 12346 --no-register --print-xml
   ```

   Without Python on the host (Linux only): `make server` listens on the same port and writes
   what it receives to `test.bin`.

3. Open http://localhost:8002. The planner sends missions from its container to `network.tcp`,
   `172.17.0.1:12346`: the Docker bridge gateway, which reaches the host on Linux. On macOS,
   Docker Desktop does not route `172.17.0.1` to the host; use `host.docker.internal` instead,
   either in the web interface's settings (**TCP host**) or as `network.tcp.host` in `gmp.yaml`.
   Send this in **Mission prompt**:

   ```text
   Drive 5 meters forward, measure the temperature, then come back to where you started.
   ```

4. The planner generates the mission, validates it against `schemas/amiga_btcpp.xsd`, verifies it,
   and sends it with its goal specification ([format](docs/robot_contract.md#4-receive-a-mission)).
   The mock robot prints both and acks. Expected shape in
   [examples/quick_start/measure_temperature.xml](examples/quick_start/measure_temperature.xml)
   (LLM output varies but must pass the same schema).

   With **Save entire mission to logs** on, the request and mission are saved in
   `logs/missions/`.

Site with a map and a fleet: [docs/orchard.md](docs/orchard.md).

## Command-line interface

Open a shell in the container:

```bash
make bash
```

This mounts `src/`, `scripts/`, `examples/`, `test/` and `logs/` from your clone, installs the
package in editable mode (edits apply without a rebuild), and reads `.env`. Then:

```bash
make run                                                     # default configuration
CONFIG=src/gpt_mission_planner/config/kinova.yaml make run   # or: gmp run --config <file>
```

The CLI prompts `Enter the specifications for your mission plan:`, then generates the mission and
sends it to the registered robots or to `network.tcp`.

In the same shell, `make webapp` serves the web interface on port 8002 using the configuration
files from your clone; `make prod` uses those built into the image. Both read `gmp.yaml`.

## Fleet

With `fleet.enabled: true` (off by default, on in `orchard.yaml`), robots register on port 8003
and send heartbeats; each mission is divided across online, idle robots by their reported schema.
With no robot registered, missions go to `network.tcp`. Formal verification applies to
single-robot missions only. Protocol: [docs/robot_contract.md](docs/robot_contract.md).

## Documentation

| Doc | Covers |
| --- | --- |
| [docs/adding_a_robot.md](docs/adding_a_robot.md) | Schema, context and configuration for your own robot |
| [docs/robot_contract.md](docs/robot_contract.md) | Registration, heartbeats, TCP mission format, ack |
| [docs/orchard.md](docs/orchard.md) | The bundled orchard site, with a fleet example |
| [docs/adding_a_site.md](docs/adding_a_site.md) | Writing a site plugin |
| [config/README.md](src/gpt_mission_planner/config/README.md) | Every configuration option |
| [experiments/README.md](experiments/README.md) | Paper prompts and reproduction |

## Tests

In the container (`make bash`) or with `pip install -e ".[dev]"`:

```bash
python -m pytest -v
```

No API keys needed; `.env` must exist for `make bash` but can be empty. Tests that need SPIN and
Spot are skipped without them.

## Contributing and support

[CONTRIBUTING.md](CONTRIBUTING.md). Issues and questions:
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
