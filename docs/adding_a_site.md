# Adding a site

Robot capabilities come from its XSD schema ([adding_a_robot.md](adding_a_robot.md)). Knowledge
of the work site (orchard, warehouse, building) comes from a **site plugin**. Reference plugin:
[`gpt_mission_planner.sites.orchard`](../src/gpt_mission_planner/sites/orchard/).

## When to write a plugin

Place names, coordinates and site rules fit in a plain-text context file; no plugin needed (see
[examples/minimal_robot/](../examples/minimal_robot/)). Write a plugin when the site needs code:

| Need | Hook | The orchard plugin |
| --- | --- | --- |
| Add the site's layout and rules to the prompt | `context_files`, `prompt_vars` | Adds `orchard_context.j2` (corners, grid size, driving and retry rules), filled from trees, rows and aisles it computes from a GPS polygon |
| Send site data to the robot with each mission | `robot_payload` | Sends the tree map with aisle entrances |
| Divide fleet missions by the site's geometry | `allocation_prompt`, `check_allocation` | Gives each robot whole tree lines and rejects plans where two robots share an aisle |
| Show missions on a map in the web interface | `has_map`, `map_overlay` | Draws the orchard outline and numbered pins on the trees the mission visits |
| Let the operator switch between layouts | `options`, `with_option` | Lists the files in `farm_polygons/` as **Site layout** |
| View or resend saved missions | `saved_state`, `from_saved` | Saves the tree map with the mission |

Every hook defaults to a no-op; override only what you need. Interface and per-hook docstrings:
[sites/base.py](../src/gpt_mission_planner/sites/base.py).

## 1. Write the plugin

Subclass `Site`. Example: a warehouse with zones listed in the configuration.

```python
# my_warehouse/site.py
from pathlib import Path

from gpt_mission_planner.sites import Site, SiteUnavailable


class WarehouseSite(Site):
    type_name = "warehouse"   # the value of mission.site.type

    def __init__(self, zones: dict[str, dict]):
        self.zones = zones    # {"dock": {"x": 0, "y": 0}, "aisle_a": {...}}

    @classmethod
    def from_config(cls, cfg, config_path, logger):
        zones = cfg.get("zones")
        if not zones:
            raise SiteUnavailable("A warehouse site needs zones.")
        return cls(zones)

    def context_files(self):
        # the site's layout and rules, added to every prompt; a .j2 file is
        # rendered with prompt_vars()
        return [str(Path(__file__).with_name("warehouse.j2"))]

    def prompt_vars(self):
        # available in .j2 context files as {{ zones }}
        return {"zones": self.zones}

    def robot_payload(self):
        # frame 2: the robot resolves zone names to coordinates
        return {"zones": self.zones}

    def allocation_prompt(self, mission, robots):
        # return None to keep the generic split; here, one zone per robot
        ...

    def check_allocation(self, plan):
        claimed = {}
        for a in plan.assignments:
            for zone in a.site_data.setdefault("zones", []):
                if zone in claimed:
                    raise ValueError(f"Zone {zone} is given to {claimed[zone]} and {a.robot_id}.")
                claimed[zone] = a.robot_id
```

Plugin rules:

- `from_config` receives the `mission.site` mapping. Resolve file paths with
  `gpt_mission_planner.paths.resolve_path(path, config_path)`. If the layout cannot be loaded,
  raise `SiteUnavailable`; the planner logs the reason and runs without a site.
- Put site rules in the plugin's context files. The packaged system prompt names no robot or
  site.
- `robot_payload` returns a JSON object. Do not use the key `mission`; the planner adds it (goal
  spec or fleet share).
- An allocation prompt may ask the LLM for a `site_data` object per assignment (see
  [orchard_fleet.j2](../src/gpt_mission_planner/sites/orchard/orchard_fleet.j2)). Validate and
  normalise it in place in `check_allocation`. A raised `ValueError` is sent back to the LLM like
  a schema error. Robots receive their `site_data` keys under `mission`, other robots' shares
  under `mission.fleet`.
- `map_overlay` is used only when `has_map = True`. Return
  `{"points": [{"lat", "lon"}], "visits": [{"lat", "lon", "order", "label"}]}`: the web interface
  draws the `points` outline and a numbered pin per visit. Sites without GPS keep
  `has_map = False` (no map).

## 2. Register it

In your package's `pyproject.toml`:

```toml
[project.entry-points."gpt_mission_planner.sites"]
warehouse = "my_warehouse.site:WarehouseSite"
```

Install it alongside the planner (`pip install -e .`, or add it to the Docker image). Installed
plugins are found by name; a plugin named like a built-in one replaces it.

## 3. Select it in the configuration

```yaml
mission:
  schema_paths:
    - "schemas/<robot>.xsd"
  context_files:
    - "context/<robot>.txt"   # .j2 files here can also use {{ zones }}
  site:
    type: warehouse
    zones:
      dock: {x: 0, y: 0}
      aisle_a: {x: 12, y: 3}
```

Keys under `site` other than `type` are passed to the plugin. An unknown `type` stops the planner
at startup with a list of installed plugins.

## 4. Test it

- Template: [test/test_sites.py](../test/test_sites.py) (orchard plugin and a warehouse plugin
  like the one above).
- Robot-side view: [scripts/mock_robot.py](../scripts/mock_robot.py) logs the frame 2 keys and
  each robot's fleet share.

## Orchard plugin files

[sites/orchard/](../src/gpt_mission_planner/sites/orchard/):

| File | What it does |
| --- | --- |
| `site.py` | `OrchardSite`: loads the polygon (`polygon_file` or inline `polygon`) and implements the hooks |
| `tree_placement_generator.py` | Places the tree grid in the GPS polygon and computes rows, aisles and their entrances |
| `orchard_context.j2` | The farm layout and driving rules added to every prompt |
| `allocation.py` | Summarises the orchard and precomputes a balanced split by whole tree lines for the allocation LLM |
| `orchard_fleet.j2` | The allocation request, which asks for `assigned_aisles` and `assigned_tree_indices` in `site_data` |
| `overlay.py` | Finds the trees that a mission visits (`MoveToTreeID`), for the map |

Configuration:
[configuration reference](../src/gpt_mission_planner/config/README.md#the-orchard-site-type-orchard).
