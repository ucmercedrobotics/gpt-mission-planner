# Robot contract

What a robot implements to be discovered by the planner and receive missions: three HTTP calls
to the planner, one TCP listener. Reference implementation:
[`scripts/mock_robot.py`](../scripts/mock_robot.py) (standard library only; runs on the robot
as-is).

The planner and robots share a network, not a machine.

---

## 0. Configuration

- Discovery URL: `http://<planner-host>:8003` (`fleet.discovery.port`), for both the web app and
  the CLI.
- If `fleet.auth_token` is set, send it in an `X-Fleet-Token` header on every call. Unset by
  default.

---

## 1. Register

Once, at startup.

```http
POST /robots/register
Content-Type: application/json
```

```json
{
  "robot_id": "amiga-01",
  "name": "Amiga #1",
  "schema": "amiga_btcpp",
  "schema_sha256": "9f2c...",
  "bt_endpoint": {
    "host": null,
    "port": 12346,
    "protocol": "tcp-lenprefix-v1"
  },
  "capabilities": {
    "actions": ["MoveToTreeID", "MoveToAisleHead", "SampleLeaf"],
    "has_manipulator": true
  },
  "status": "idle",
  "battery_pct": 0.87,
  "position": {"lat": 37.361, "lon": -120.4318},
  "heartbeat_interval_s": 5
}
```

| Field | Required | Notes |
| --- | --- | --- |
| `robot_id` | yes | Stable across reboots (serial or hostname). No `/` or `\` (used in URLs and log filenames). |
| `schema` | yes | XSD stem of the robot's action pool, e.g. `amiga_btcpp`. `amiga_btcpp.xsd` and `schemas/amiga_btcpp.xsd` are reduced to the stem. |
| `bt_endpoint.port` | yes | Port of the behavior-tree receiver. |
| `bt_endpoint.host` | no | Send `null`: the planner uses the request's source IP, which works through NAT and port-mapped containers. Set it only behind a port-forward the planner cannot infer. |
| `schema_sha256` | no | sha256 of the robot's XSD. Enables drift warnings. |
| `capabilities.actions` | no | Subset of the schema's actions the robot executes. Omitted = all. Extra keys are preserved. |
| `status` | no | `idle` \| `busy` \| `error`. Default `idle`. |
| `battery_pct` | no | 0.0–1.0. Robots below `fleet.allocation.min_battery_pct` are skipped. |
| `heartbeat_interval_s` | no | Default 5. |

Response:

```json
{
  "ok": true,
  "robot_id": "amiga-01",
  "ttl_s": 15,
  "heartbeat_url": "/robots/amiga-01/heartbeat",
  "schema_known": true,
  "schema_matches": true
}
```

- Registration is idempotent: re-POST on reconnect, on config change, or when a heartbeat returns
  404. The same `robot_id` replaces the previous record.
- `schema_known: false`: the planner has no `schemas/<schema>.xsd`. The robot is listed but never
  assigned work.
- `schema_matches: false`: the planner's copy of the schema differs from `schema_sha256`. Plans
  may use actions the robot does not implement.

---

## 2. Heartbeat

Every `heartbeat_interval_s`.

```http
POST /robots/amiga-01/heartbeat
```

```json
{
  "status": "busy",
  "battery_pct": 0.83,
  "position": {"lat": 37.3612, "lon": -120.4315},
  "current_mission_id": "a3f1c9"
}
```

All fields optional; `{}` is a valid ping. Response: `{"ok": true}`.

**404** = the planner restarted and lost the roster. Re-register.

| Since last heartbeat | State | Assigned new work |
| --- | --- | --- |
| ≤ `stale_after_s` (8 s) | `online` | yes, if `idle` |
| ≤ `heartbeat_ttl_s` (15 s) | `stale` | no |
| > `heartbeat_ttl_s` | `offline` | no |
| > max(300 s, 20 × `heartbeat_ttl_s`) | removed | no |

Eligible for allocation: `online`, `idle`, known schema, battery ≥ `min_battery_pct`. Set
`status: busy` while executing and `idle` when done, or the planner can assign a second mission.

---

## 3. Deregister

Optional, on clean shutdown. Without it, the robot goes `offline` after `heartbeat_ttl_s`.

```http
DELETE /robots/amiga-01
```

---

## 4. Receive a mission

The robot listens; the planner connects to `bt_endpoint.port` as a TCP client. The planner's
container does not publish this port, so a robot can bind it on the same host.

```
PLANNER -> ROBOT   [uint32 BE len][ XML behavior tree                   ]
PLANNER -> ROBOT   [uint32 BE len][ JSON site payload + mission metadata ]  (omitted if neither)
                   -- planner calls shutdown(SHUT_WR) --
ROBOT   -> PLANNER [uint32 BE len][ JSON ack                            ]
```

| Frame | Direction | Content |
| --- | --- | --- |
| 1 | planner → robot | 4-byte big-endian length, then raw XML bytes |
| 2 (optional) | planner → robot | 4-byte big-endian length, then a UTF-8 JSON object: the site plugin's payload plus `mission` |
| 3 (optional) | robot → planner | 4-byte big-endian length, then the UTF-8 JSON ack |

- Read frames until EOF (the planner half-closes after its last frame), then write the ack on
  the same socket.
- Frame 2 keys other than `mission` come from the site plugin (`mission.site`,
  [adding_a_site.md](adding_a_site.md)). Without a site, frame 2 holds only `mission` and is sent
  only when there is a goal spec or a fleet share.
- Orchard plugin ([orchard.md](orchard.md)): `traversal_axis`, `trees`
  (`tree_index,row,col,lat,lon`), `aisle_entrances`, `aisle_to_entrance_indices`.

### Ack

```json
{"accepted": true, "robot_id": "amiga-01", "mission_id": "a3f1c9", "error": null}
```

| Robot response | Planner records |
| --- | --- |
| `"accepted": true` | `dispatched` |
| `"accepted": false, "error": "<reason>"` | `rejected`, with the reason |
| Close without ack | `unacknowledged` |
| Connection or send fails | `unreachable` |

### Fleet mission metadata

For a fleet mission, `mission` holds this robot's share (the keys of the plugin's `site_data`)
and the other robots' shares under `fleet`. Orchard example:

```json
{
  "traversal_axis": "column",
  "trees": [{"tree_index": 1, "row": 1, "col": 1, "lat": 37.36, "lon": -120.43, "row_waypoints": []}],
  "aisle_entrances": [{"entrance_index": 1, "lat": 37.36, "lon": -120.43}],
  "aisle_to_entrance_indices": {"1": [1, 2]},

  "mission": {
    "mission_id": "a3f1c9",
    "robot_id": "amiga-01",
    "assigned_tree_indices": [1, 2, 3],
    "assigned_aisles": [1, 2, 3, 4],
    "fleet": [
      {"robot_id": "amiga-02", "assigned_aisles": [5, 6, 7], "assigned_tree_indices": [73, 74]}
    ]
  }
}
```

- Every robot receives the full site payload; `assigned_*` scopes this robot's work.
- Aisles are the lanes between tree lines, numbered from 1. With `traversal_axis: "row"` there
  are `rows - 1` aisles, aisle *k* between rows *k* and *k+1*; likewise for `"column"`.
- `fleet` is advisory: zones owned by other robots.
- Echo `mission_id` in the ack and send it as `current_mission_id` in heartbeats while executing.

### Goal spec (single-robot missions)

With formal verification on, a single-robot mission carries its verified LTL goal spec in
`mission`. This includes a fleet with exactly one eligible robot. Missions split across two or
more robots are not verified and carry no spec. The spec defines what the mission must achieve,
not the route, so a replan can be checked against it.

```json
"mission": {
  "mission_id": "1765400000_a3f1c9d2",
  "ltl_macros": "#define sample_tree_12_done (sample_tree_12.action.actionType == SampleLeaf)\n#define visit_tree_4_done (visit_tree_4.action.actionType == MoveToTreeID)",
  "ltl": "ltl mission { <> sample_tree_12_done && <> visit_tree_4_done }",
  "goal_tasks": ["sample_tree_12", "visit_tree_4"],
  "ltl_sha256": "..."
}
```

| Key | Meaning |
| --- | --- |
| `goal_tasks` | `name` attributes of the tasks that achieve the goals (unique in the tree). A replan must keep them; other tasks are route. |
| `ltl_macros` | One proposition per goal: true once the named task has run with that action type. A forbidden goal absent from the plan is `(0)`. |
| `ltl` | SPIN formula over the propositions. |
| `ltl_sha256` | sha256 of `ltl_macros + "\n" + ltl`. Identical on resend. |

---

## 5. Fleet planning

1. Eligible robots' schemas are collected and deduplicated (two Amigas → one `amiga_btcpp.xsd`
   in the prompt).
2. One LLM call divides the mission across the roster, respecting each robot's action pool.
3. One behavior tree is generated per robot and validated against the available schemas.
4. Each tree is sent to its robot's `bt_endpoint`.

Routing uses `robot_id`, not the validating schema. A plan for a robot that validates only
against a different robot's schema is treated as a mis-generation and retried.

---

## 6. Testing with the mock robot

```bash
# terminal 1: planner with fleet discovery and the orchard site
make prod CONFIG=orchard.yaml

# terminals 2 and 3: two robots on different BT ports
python3 scripts/mock_robot.py --robot-id amiga-01 --bt-port 12346
python3 scripts/mock_robot.py --robot-id amiga-02 --bt-port 12347

# check discovery
curl -s http://localhost:8003/robots | python3 -m json.tool
```

Request a mission covering the whole orchard; it is split between the two robots.

| Flag | Effect |
| --- | --- |
| `--planner <url>` | Discovery URL (default `http://localhost:8003`) |
| `--reject "<reason>"` | Reject every mission |
| `--no-ack` | Close without acking |
| `--schema kinova_gen3_6dof` | Register a different schema (mixed fleet) |
| `--print-xml` | Print the received behavior tree |
| `--no-listen` | Register and heartbeat only; missions go to your real executor on `--bt-port` |
| `--no-register` | Listen only, no fleet registration |

`Address already in use` on `--bt-port`: the port is held by your executor (use `--no-listen`)
or another mock (use another port).

---

## Compatibility

- Planners before site plugins always sent `"trees": []` in frame 2. Read `trees` with a default.
- `aisle_entrances` / `aisle_to_entrance_indices` were previously `row_entrances` /
  `row_to_entrance_indices`.
- Receivers without ack support still work; the planner records `unacknowledged`.
