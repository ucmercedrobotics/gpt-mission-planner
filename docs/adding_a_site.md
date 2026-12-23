# Adding a site

The planner keeps two kinds of knowledge apart:

- **The robot**: what it can do. This comes from its XSD schema
  ([adding_a_robot.md](adding_a_robot.md)).
- **The site**: the place where the robots work, such as an orchard, a warehouse or a building.
  This comes from a **site plugin**.

The planner core never assumes a kind of site. The orchard support that we use in the field is
one plugin, [`gpt_mission_planner.sites.orchard`](../src/gpt_mission_planner/sites/orchard/), and
it is the worked example in this guide.

## Do you need a plugin?

Often you don't. A context file is plain text that goes into every prompt. It is enough to give
the LLM the names of places, their coordinates or the site's rules, as
[examples/minimal_robot/](../examples/minimal_robot/) does. Write a plugin when the site needs
code, for example to:

| Need | Hook | The orchard plugin |
| --- | --- | --- |
| Add the site's layout and rules to the prompt | `context_files`, `prompt_vars` | Adds `orchard_context.j2` (corners, grid size, driving and retry rules), filled from trees, rows and aisles it computes from a GPS polygon |
| Send site data to the robot with each mission | `robot_payload` | Sends the tree map with aisle entrances |
| Divide fleet missions by the site's geometry | `allocation_prompt`, `check_allocation` | Gives each robot whole tree lines and rejects plans where two robots share an aisle |
| Show missions on a map in the web interface | `has_map`, `map_overlay` | Draws the orchard outline and numbered pins on the trees the mission visits |
| Let the operator switch between layouts | `options`, `with_option` | Lists the files in `farm_polygons/` as **Site layout** |
| View or resend saved missions | `saved_state`, `from_saved` | Saves the tree map with the mission |

Every hook has a default that does nothing, so a plugin overrides only what it needs. The
interface, with a docstring for each hook, is in
[sites/base.py](../src/gpt_mission_planner/sites/base.py).

## 1. Write the plugin

A plugin is a subclass of `Site`. Here is a warehouse whose zones the operator lists in the
configuration:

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

Some rules that the planner relies on:

- `from_config` gets the `mission.site` mapping. Resolve file paths in it with
  `gpt_mission_planner.paths.resolve_path(path, config_path)`. If the layout cannot be loaded,
  raise `SiteUnavailable`: the planner then logs the reason and runs without a site.
- The packaged system prompt names no robot and no site. Put the site's rules in its context
  files, as the orchard does with its driving rules and with which moves to retry.
- `robot_payload` returns a JSON object. The planner adds a `mission` key to it, which holds the
  goal spec or the robot's share of a fleet mission, so don't use that key yourself.
- An allocation prompt can ask the LLM for a `site_data` object in each assignment (see
  [orchard_fleet.j2](../src/gpt_mission_planner/sites/orchard/orchard_fleet.j2)). In
  `check_allocation`, validate and normalise it in place. A `ValueError` goes back to the LLM
  with its message, as a schema error does. The robot receives its `site_data` keys under
  `mission`, and the other robots' shares under `mission.fleet`.
- `map_overlay` is used only when `has_map = True`. It returns GPS points:
  `{"points": [{"lat", "lon"}], "visits": [{"lat", "lon", "order", "label"}]}`. The web
  interface draws the outline of `points` and a numbered pin for each visit. A site without GPS
  coordinates leaves `has_map` false, and the web interface shows no map.

## 2. Register it

Declare the plugin in your package's `pyproject.toml`, under the planner's entry-point group:

```toml
[project.entry-points."gpt_mission_planner.sites"]
warehouse = "my_warehouse.site:WarehouseSite"
```

Install your package next to the planner (`pip install -e .`, or add it to the Docker image). The
planner finds every installed plugin by its name. A plugin with the same name as a built-in one
replaces it.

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

The keys under `site`, apart from `type`, belong to your plugin. If `type` names no installed
plugin, the planner refuses to start and lists the plugins it knows.

## 4. Test it

[test/test_sites.py](../test/test_sites.py) tests the orchard plugin and a small warehouse plugin
like the one above. Use it as a template. To see the frame 2 that a robot receives, run
[scripts/mock_robot.py](../scripts/mock_robot.py), which logs the keys of frame 2 and each
robot's share of a fleet mission.

## The orchard plugin

The orchard plugin is in [sites/orchard/](../src/gpt_mission_planner/sites/orchard/):

| File | What it does |
| --- | --- |
| `site.py` | `OrchardSite`: loads the polygon (`polygon_file` or inline `polygon`) and implements the hooks |
| `tree_placement_generator.py` | Places the tree grid in the GPS polygon and computes rows, aisles and their entrances |
| `orchard_context.j2` | The farm layout and driving rules added to every prompt |
| `allocation.py` | Summarises the orchard and precomputes a balanced split by whole tree lines for the allocation LLM |
| `orchard_fleet.j2` | The allocation request, which asks for `assigned_aisles` and `assigned_tree_indices` in `site_data` |
| `overlay.py` | Finds the trees that a mission visits (`MoveToTreeID`), for the map |

Its configuration is described in the
[configuration reference](../src/gpt_mission_planner/config/README.md#the-orchard-site-type-orchard).
