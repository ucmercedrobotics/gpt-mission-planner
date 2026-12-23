# Planner configuration

Each YAML file in this folder is a full planner configuration. Pick one with:

```bash
gmp run --config <file>.yaml      # CLI
gmp serve --config <file>.yaml    # web app
```

Without `--config`, the planner uses the `GMP_CONFIG` environment variable, then `gmp.yaml` in the
working directory, then `default.yaml` from this folder. `make run` / `make webapp` pass `CONFIG=<file>` through.

Relative paths in a config are resolved against the working directory first, then against the
config file's folder, then against the installed package (so `resources/...` names a context file
shipped with the planner). Schema paths such as `schemas/amiga_btcpp.xsd` are looked up in
`./schemas/` first, then in the schemas shipped with the package.

| File | Purpose |
| --- | --- |
| `default.yaml` | Default config: one robot (`amiga_btcpp`), no site, no fleet discovery. |
| `orchard.yaml` | The default with the orchard site and fleet discovery on ([docs/orchard.md](../../../docs/orchard.md)). |
| `kinova.yaml` | Kinova manipulator only. |
| `farm_polygons/` | Orchard layouts for the orchard site plugin (`mission.site.polygon_file`). |

## `logging`

| Key | Type | Description |
| --- | --- | --- |
| `level` | string | Python log level: `DEBUG`, `INFO`, `WARNING`, `ERROR`. `DEBUG` also logs every LLM request payload. |

## `auth`

| Key | Type | Description |
| --- | --- | --- |
| `token_env_file` | path | `.env` file holding the provider API keys (e.g. `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`). |

## `planner`

### `planner.retries`

| Key | Type | Description |
| --- | --- | --- |
| `max` | int | Maximum number of times the LLM may try to fix a plan that fails XML or LTL validation. |

### `planner.generation`

| Key | Type | Description |
| --- | --- | --- |
| `max_tokens` | int | Maximum tokens in each LLM response. |
| `reasoning_effort` | string | Reasoning effort sent to every model (`none`, `low`, `medium`, `high`). `default.yaml`: `medium`; `high` if omitted. Temperature is never sent. |
| `system_prompt` | string | System prompt for mission generation: the name of a prompt in [system_prompts/](../system_prompts/), or the path of a `.j2` file, such as a paper prompt in [experiments/system_prompts/](../../../experiments/system_prompts/). Defaults to `default`. |

### `planner.validation`

| Key | Type | Description |
| --- | --- | --- |
| `lint_xml` | bool | Validate the generated mission XML against the schemas in `mission.schema_paths`. The web app can override this per request. |
| `ltl_enabled` | bool | Turn on formal verification: generate an LTL spec for each mission and check it with Spot and SPIN. Requires `spin_path` and BT.CPP schemas: the actions that SPIN models are read from each schema's `<xs:group name="ActionGroup">`. The Docker image includes SPIN and Spot. |

### `planner.formal_verification`

Only used when `planner.validation.ltl_enabled` is `true`.

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `spin_path` | path | | Spin executable, e.g. `spin` if it is on `PATH`. |
| `human_review` | bool | `false` | `true`: you approve the example runs at a `y/n` prompt. `false`: the LLM arbiter (`llm.routing.arbiter`) approves them. CLI only; the web app always uses the arbiter. |
| `example_runs` | int | `5` | Number of accepting runs sampled from the LTL automaton and shown to the reviewer. |

## `llm`

Model names use [LiteLLM](https://docs.litellm.ai/docs/providers) format, e.g.
`openai/gpt-6.2-sol`, `anthropic/claude-opus-5-5`, `hosted_vllm/openai/gpt-oss-120b`.

### `llm.routing`

| Key | Type | Description |
| --- | --- | --- |
| `mode` | string | `online`: always use `online_model`. `offline`: always use `offline_model`. `auto`: use `online_model` when the internet is reachable, otherwise `offline_model`. |
| `online_model` | string | Model for mission XML generation when online. Required. |
| `offline_model` | string | Model for mission XML generation when offline. Falls back to `online_model` if unset. |
| `ltl.online_model` | string \| null | LTL generation model when online. `null` = same as `online_model`. |
| `ltl.offline_model` | string \| null | LTL generation model when offline. `null` = same as `offline_model`. |
| `arbiter.online_model` | string \| null | Model that reviews the example runs in place of a human, when online. `null` = same as `online_model`. |
| `arbiter.offline_model` | string \| null | Arbiter model when offline. `null` = same as `offline_model`. |

The `ltl` and `arbiter` blocks are optional. Without them, every step uses the
mission XML model.

### `llm.endpoints`

| Key | Type | Description |
| --- | --- | --- |
| `online_api_base` | URL \| null | API base for online models. `null` = the provider's default endpoint. |
| `offline_api_base` | URL \| null | API base for offline models, e.g. a local vLLM server (`http://172.17.0.1:8000/v1`). |

Each mode's endpoint is shared by all three models (XML, LTL, arbiter) in that mode.

## `mission`

| Key | Type | Description |
| --- | --- | --- |
| `log_directory` | path | Where generated XML, LTL, Promela and payloads are written. Created if missing. |
| `schema_paths` | list[path] | XSD schemas the generated XML must match. In fleet mode, the web app uses the schemas of the selected robots instead. |
| `context_files` | list[path] | Prompt and context files (text, GeoJSON, etc.) added to the system prompt. `.j2` files are rendered as Jinja templates. The web app preselects these and lets you change them. |
| `site` | mapping | The site plugin: what the planner knows about where the robots work. Omit it to plan from the schemas and context files alone. See below. |
| `site.type` | string | Which plugin: `orchard` (built in), or the name of an installed plugin ([docs/adding_a_site.md](../../../docs/adding_a_site.md)). An unknown type stops the planner. Its other keys are the plugin's own. |

`mission.farm` (before site plugins) is still read, as `site` with `type: orchard`, and logs a
deprecation warning.

### The orchard site (`type: orchard`)

| Key | Type | Description |
| --- | --- | --- |
| `site.polygon_file` | path | Orchard layout from `farm_polygons/`. The web app offers the other files there as **Site layout**. |
| `site.polygon` | mapping | Inline orchard layout, used if `polygon_file` is missing or unreadable. Same format as a polygon file. |

If neither layout can be read, the planner logs a warning and runs without a site.

The orchard adds its own context file to the prompt, the farm layout and driving rules in
[sites/orchard/orchard_context.j2](../sites/orchard/orchard_context.j2), so do not list it in
`context_files`. Other `.j2` context files get the variables `farm_polygon` and `tree_points`;
`sites/orchard/orchard_raw_gps.j2` uses them to list every tree's GPS position.

#### Farm polygon files

```yaml
points:               # corners, clockwise from the north-west corner
  - {lon: -120.43214356, lat: 37.36138382}
  - ...
dimensions:           # tree grid, counted from north to south
  - {row: 8, col: 18}
traversal_axis: "row" # "row" or "column" (default "row")
perimeter_margin_m: 5.0  # optional, default 5.0
```

List `points` in the order north-west, north-east, south-east, south-west.
In any other order the web app can't draw the trees in the right places.

## `network`

| Key | Type | Description |
| --- | --- | --- |
| `tcp.host` | string | Robot to send missions to when the fleet is disabled or no robot has registered. The web app can override it per request. |
| `tcp.port` | int | Port for `tcp.host`. |

## `fleet`

Default = value used when the key is omitted. `default.yaml` sets `allocation.min_battery_pct: 0.2`
and `allocation.max_robots_per_mission: 4`.

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `enabled` | bool | `false` | Turn on robot discovery and multi-robot allocation. |
| `discovery.host` | string | `0.0.0.0` | Interface for the discovery API. Robots `POST /robots/register` and then send heartbeats. |
| `discovery.port` | int | `8003` | Port for the discovery API. |
| `discovery.heartbeat_ttl_s` | float | `15` | Seconds without a heartbeat before a robot is treated as offline. |
| `discovery.stale_after_s` | float | `8` | Seconds without a heartbeat before a robot is marked stale and gets no new work. |
| `auth_token` | string \| null | `null` | If set, every discovery call must send it in an `X-Fleet-Token` header. |
| `registry_file` | path \| null | `logs/robots.json` | Where registered robots are saved across restarts. `null` keeps them in memory only. |
| `static_robots` | list | `[]` | Robots that can't register themselves; they are always treated as online. Each entry has `robot_id`, `schema`, `port` and optionally `host`, `name`, `actions`. |
| `allocation.require_idle` | bool | `true` | Only assign missions to robots whose status is `idle`. |
| `allocation.min_battery_pct` | float | `0.0` | Minimum battery level as a fraction (`0.2` = 20%). `0` turns the check off. |
| `allocation.max_robots_per_mission` | int \| null | `null` | Upper limit on the number of robots per mission. `null` = no limit. |

Example static robot:

```yaml
static_robots:
  - robot_id: kinova-bench
    schema: kinova_gen3_6dof   # schemas/<schema>.xsd
    host: 192.168.1.20
    port: 12346
```
