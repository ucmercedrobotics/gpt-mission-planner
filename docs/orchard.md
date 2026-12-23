# The orchard site

The orchard is the site plugin that ships with the planner
([sites/orchard/](../src/gpt_mission_planner/sites/orchard/)). From a GPS polygon, it derives the
orchard's trees, rows and aisles and describes them to the LLM, sends the tree map to the robot
with each mission, gives each robot of a fleet whole aisles, and draws the orchard on the web
interface's map.

[orchard.yaml](../src/gpt_mission_planner/config/orchard.yaml) is the default configuration with
the orchard site and fleet discovery on. The site's options are in the
[configuration reference](../src/gpt_mission_planner/config/README.md#the-orchard-site-type-orchard).

## Example: a fleet mission

1. Start the planner with the orchard configuration:

   ```bash
   make prod CONFIG=orchard.yaml     # or: gmp serve --config orchard.yaml
   ```

2. In a second terminal, start the [mock robot](../scripts/mock_robot.py). Like a real robot, it
   registers with the planner on port 8003 and listens for missions on port 12346.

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

5. The planner generates and verifies the mission, then sends it to `amiga-01` with the tree map in
   frame 2. The mock robot prints it, and the web interface shows it with a map of the trees it
   visits. [examples/orchard_demo/](../examples/orchard_demo/) has missions for this request
   (`multirow_navigation.xml`) and others.

6. Stop the mock robot with Ctrl-C. It deregisters from the planner.

To try more than one robot, start a second mock robot with `--robot-id amiga-02 --bt-port 12347`
and ask for a mission that covers the whole orchard. The planner divides it between the two by
aisle. Fleet missions are not formally verified.

## Example requests

![Explicit queries](images/explicit.png)

![Implicit queries](images/implicit.png)

![Farmer queries](images/farmer.png)
