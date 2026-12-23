# Experiments

Paper material not needed to run the planner: system prompts, experiment site data, a scratch
notebook.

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
| `iros_2025.j2` | IROS 2025 | |
| `rap_2026.j2` | RAP 2026 | `rap-2026` |
| `tfr_2026.j2` | An End-to-End Software Architecture Integrating Natural Language Mission Planning and Behavior Trees for Precision Agriculture (T-FR 2026) | `tfr-2026` |
| `iros_2027.j2` | The planner's default prompt, [system_prompts/default.j2](../src/gpt_mission_planner/system_prompts/default.j2), started as a copy of this one. | |

A paper prompt on the current planner does not reproduce the paper's results exactly. To
reproduce: `git checkout <release>`.

## Other material

- [sites/](sites/): GeoJSON, KML and waypoint files for the orchard sites used in the experiments.
- [sandbox.ipynb](sandbox.ipynb): a scratch notebook.
