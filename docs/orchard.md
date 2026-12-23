# The orchard site

The orchard is the site plugin that ships with the planner
([sites/orchard/](../src/gpt_mission_planner/sites/orchard/)). From a GPS polygon of the orchard,
it:

- derives the tree positions, rows, aisles and aisle entrances, and describes them to the LLM, so
  that a request can name trees ("visit Tree 4") or rows;
- sends the tree map to the robot with each mission (frame 2, see
  [robot_contract.md](robot_contract.md#4-receive-a-mission));
- divides a fleet mission by giving each robot whole aisles;
- draws the orchard, and the trees that a mission visits, on a map in the web interface.

To use it, start the planner with
[orchard.yaml](../src/gpt_mission_planner/config/orchard.yaml), the default configuration with the
orchard site and fleet discovery on:

```bash
make prod CONFIG=orchard.yaml               # Docker
gmp serve --config orchard.yaml             # Python package
```

## Configuration

```yaml
mission:
  site:
    type: orchard
    polygon_file: "farm_polygons/reza_medium.yaml"
```

`polygon_file` names an orchard layout (corner coordinates, rows and columns) from
[config/farm_polygons/](../src/gpt_mission_planner/config/farm_polygons/). **Site layout** in the
web interface's settings picks another one for a request.

The LLM gets a condensed description of the orchard
([orchard_context.j2](../src/gpt_mission_planner/sites/orchard/orchard_context.j2)), because a
large orchard's tree positions do not fit in the context window. For a small orchard, add
`sites/orchard/orchard_raw_gps.j2` to `context_files` to give it every tree's GPS position. That
template works only with the orchard site.

## Example: a mission for one robot in the fleet

Here the mock robot in [scripts/mock_robot.py](../scripts/mock_robot.py) registers with fleet
discovery like a real robot. You need the `.env` keys from the
[README](../README.md#models-and-api-keys).

1. Start the planner with the orchard configuration:

   ```bash
   make prod CONFIG=orchard.yaml
   ```

2. In a second terminal, start a mock robot. It registers with the planner's discovery API on
   port 8003, listens for missions on port 12346 and prints each behavior tree that it receives.

   ```bash
   python3 scripts/mock_robot.py --robot-id amiga-01 --bt-port 12346 --print-xml
   ```

3. Confirm that the planner sees the robot:

   ```bash
   curl -s http://localhost:8003/robots | python3 -m json.tool
   ```

   The response lists `amiga-01` with `"liveness": "online"` and `"eligible": true`.

4. Open http://localhost:8002. In the settings, keep **Target** at **Auto (discovered fleet)**.
   Enter this request in **Mission prompt** and send it:

   ```text
   Can you please visit Tree 1 and Tree 4, but don't approach them?
   ```

5. The planner generates the mission, validates it against `schemas/amiga_btcpp.xsd` and sends it
   to `amiga-01`, with the tree map in frame 2. The mock robot logs it and acknowledges it
   (shortened here):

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

   The web interface shows the XML and a map of the trees that the mission visits.
   [examples/orchard_demo/multirow_navigation.xml](../examples/orchard_demo/multirow_navigation.xml)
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

   The other files in [examples/orchard_demo/](../examples/orchard_demo/) are missions for other
   requests.

6. Stop the mock robot with Ctrl-C. It deregisters from the planner.

To try more than one robot, start a second mock robot with `--robot-id amiga-02 --bt-port 12347`,
and ask for a mission that covers the whole orchard. The planner divides it between the two by
aisle.

## Example requests

![Explicit queries](images/explicit.png)

![Implicit queries](images/implicit.png)

![Farmer queries](images/farmer.png)
