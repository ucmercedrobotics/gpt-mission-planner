# Experiments

Material from our papers that the planner does not need in order to run: the system prompts used
in each paper, the site data behind the experiments, and a scratch notebook.

## Paper prompts

To plan with a paper's prompt, set it in your `gmp.yaml`:

```yaml
planner:
  generation:
    system_prompt: "experiments/system_prompts/icra_2026.j2"
```

The path is relative to the repository root. `make prod` mounts this folder into the container.

| Prompt | Paper | Release |
| --- | --- | --- |
| `icra_2025.j2` | Leveraging LLMs for Mission Planning in Precision Agriculture (ICRA 2025) | `icra-2025` |
| `ifac_2025.j2` | One for All: LLM-Based Heterogeneous Mission Planning in Precision Agriculture (IFAC 2025) | `ifac-2025` |
| `icra_2026.j2` | As You Wish: Mission Planning with Formal Verification Using LLMs in Precision Agriculture (ICRA 2026) | `icra-2026` |
| `tfr_2026.j2` | An End-to-End Software Architecture Integrating Natural Language Mission Planning and Behavior Trees for Precision Agriculture (T-FR 2026) | `tfr-2026` |
| `iros_2027.j2` | The planner's default prompt, [system_prompts/default.j2](../src/gpt_mission_planner/system_prompts/default.j2), started as a copy of this one. | |

A prompt run with the current planner does not reproduce a paper's results exactly. To reproduce
a paper, check out its release: `git checkout <release>`.

## Other material

- [sites/](sites/): GeoJSON, KML and waypoint files for the orchard sites used in the experiments.
- [sandbox.ipynb](sandbox.ipynb): a scratch notebook.
