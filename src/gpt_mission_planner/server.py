import os
import logging
import tempfile
import shutil
import time
import json
import uuid
import yaml
import mimetypes
import subprocess
from typing import Any

from pathlib import Path
from fastapi import FastAPI, File, UploadFile, Form, Body, Request
from fastapi.responses import StreamingResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

from gpt_mission_planner.mission_planner import (
    MissionPlanner,
    MissionPlannerConfig,
    ModelRoutingConfig,
)
from gpt_mission_planner.llm_setup import require_model_credentials
from gpt_mission_planner.network_interface import NetworkInterface
from gpt_mission_planner.fleet.config import (
    build_registry,
    eligible_robots,
    load_fleet_config,
)
from gpt_mission_planner.fleet.dispatcher import FleetDispatcher
from gpt_mission_planner.fleet.schema_index import (
    list_schema_stems,
    schema_path,
    schema_stem,
)
from gpt_mission_planner.fleet.service import robot_views, start_fleet_service
from gpt_mission_planner.sites import (
    Site,
    load_saved_site,
    load_site,
    save_site,
    site_files,
)
from gpt_mission_planner.utils.log_utils import setup_logging
from gpt_mission_planner.utils.mission_spec import (
    frame2_payload,
    mission_spec_payload,
    planner_mission_payload,
    read_mission_spec,
    write_mission_spec,
)
from gpt_mission_planner.utils.os_utils import require_verification_tools
from gpt_mission_planner.paths import (
    CONTEXT_DIR,
    WEB_DIR,
    config_path,
    resolve_path,
    resolve_system_prompt,
)

host = os.getenv("HOST", "127.0.0.1")
port = int(os.getenv("PORT", 8002))

setup_logging("INFO")
logger = logging.getLogger(__name__)

PROMPTS_DIR = CONTEXT_DIR / "prompts"

# $GMP_CONFIG (set by `gmp serve --config`), else the packaged default
CONFIG_PATH = config_path()
CONFIG_DIR = CONFIG_PATH.parent
logger.info("Using config %s", CONFIG_PATH)

with open(CONFIG_PATH, "r") as f:
    config_yaml = yaml.safe_load(f)

# the config's .env, relative to the working directory (as the CLI loads it)
load_dotenv(config_yaml["auth"]["token_env_file"])

mission_cfg: dict[str, Any] = config_yaml["mission"]
planner_cfg: dict[str, Any] = config_yaml["planner"]
generation_cfg: dict[str, Any] = planner_cfg["generation"]
validation_cfg: dict[str, Any] = planner_cfg["validation"]
verification_cfg: dict[str, Any] = planner_cfg["formal_verification"]
llm_cfg: dict[str, Any] = config_yaml["llm"]
routing_cfg: dict[str, Any] = llm_cfg["routing"]
endpoints_cfg: dict[str, Any] = llm_cfg["endpoints"]
network_cfg: dict[str, Any] = config_yaml["network"]["tcp"]

# Refuse to start rather than hand out unverified plans.
if validation_cfg.get("ltl_enabled", False):
    require_verification_tools(str(verification_cfg.get("spin_path", "")))
# ...and rather than fail on the first request for want of an API key. The web
# app always uses the LLM arbiter, never human review.
require_model_credentials(
    ModelRoutingConfig.from_config(routing_cfg, endpoints_cfg, logger),
    bool(validation_cfg.get("ltl_enabled", False)),
)
SYSTEM_PROMPT = resolve_system_prompt(generation_cfg.get("system_prompt"), CONFIG_PATH)

# Robots register against a dedicated port so the address they are configured
# with does not depend on whether the operator launched the web app or the CLI.
fleet_cfg = load_fleet_config(config_yaml)
fleet_registry = build_registry(fleet_cfg, logger) if fleet_cfg.enabled else None
fleet_dispatcher = FleetDispatcher(logger) if fleet_cfg.enabled else None
if fleet_registry is not None:
    start_fleet_service(
        fleet_registry, logger, fleet_cfg.host, fleet_cfg.port, fleet_cfg.auth_token
    )


def _resolve_config_path(config_path: str, candidate: str) -> Path:
    return resolve_path(candidate, config_path)


def _own_context_files() -> dict[str, Path]:
    """Context files from the config that are not packaged prompts (a robot's
    own, e.g. context/my_robot.txt), by the name the config gives them."""
    configured = mission_cfg.get("context_files") or []
    if isinstance(configured, str):
        configured = [configured]
    own: dict[str, Path] = {}
    for name in configured:
        if not isinstance(name, str) or not name.strip():
            continue
        path = _resolve_config_path(str(CONFIG_PATH), name)
        if path.is_file() and CONTEXT_DIR not in path.parents:
            own[name] = path
    return own


# The configured site plugin, built once (None: no site). A request may pick
# another of its layouts (`siteOption`), built per request.
SITE: Site | None = load_site(mission_cfg, CONFIG_PATH, logger)


logging_level = config_yaml.get("logging", {}).get("level", "INFO")
setup_logging(logging_level)

app = FastAPI()

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


_whisper_model = None

CONTENT_TYPE_EXTENSION_MAP: dict[str, str] = {
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/x-m4a": ".m4a",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "video/quicktime": ".mov",
    "audio/3gpp": ".3gp",
    "audio/x-caf": ".caf",
}


def _infer_audio_suffix(upload_file: UploadFile) -> str:
    """Best-effort detection of a useful file suffix for temporary audio files."""
    if upload_file.filename:
        suffix = Path(upload_file.filename).suffix.lower()
        if suffix:
            return suffix

    if upload_file.content_type:
        content_type = upload_file.content_type.lower()
        if content_type in CONTENT_TYPE_EXTENSION_MAP:
            return CONTENT_TYPE_EXTENSION_MAP[content_type]
        guessed = mimetypes.guess_all_extensions(content_type)
        if guessed:
            return guessed[0]

    return ".tmp"


def _convert_to_mp3(source_path: str) -> str:
    """Convert arbitrary audio file at source_path to mp3 if needed."""
    if Path(source_path).suffix.lower() == ".mp3":
        return source_path

    if shutil.which("ffmpeg") is None:
        logger.warning(
            "ffmpeg not found; skipping conversion and using original audio file."
        )
        return source_path

    fd, mp3_path = tempfile.mkstemp(suffix=".mp3")
    os.close(fd)
    command = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        source_path,
        "-vn",
        "-codec:a",
        "libmp3lame",
        "-q:a",
        "2",
        mp3_path,
    ]
    try:
        subprocess.run(
            command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
    except FileNotFoundError as exc:
        logger.error("ffmpeg not found while converting audio: %s", exc)
        os.remove(mp3_path)
        return source_path
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode("utf-8", errors="ignore") if exc.stderr else ""
        logger.error("ffmpeg conversion failed: %s", stderr.strip())
        os.remove(mp3_path)
        return source_path

    return mp3_path


def transcribe(path: str) -> str:
    return transcribe_local(path)


def transcribe_local(path: str) -> str:
    global _whisper_model
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        logger.error("faster-whisper not available: %s", exc)
        raise

    model_name = os.getenv("WHISPER_MODEL", "small")
    device = os.getenv("WHISPER_DEVICE", "cpu")
    compute_type = os.getenv("WHISPER_COMPUTE_TYPE", "int8")

    if _whisper_model is None:
        _whisper_model = WhisperModel(
            model_name,
            device=device,
            compute_type=compute_type,
        )

    segments, _info = _whisper_model.transcribe(path)
    text = "".join(segment.text for segment in segments).strip()
    return text


@app.get("/")
async def index():
    index_path = WEB_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse(
            "<h1>Missing web UI</h1><p>Expected gpt_mission_planner/web/index.html</p>",
            status_code=404,
        )
    html = index_path.read_text(encoding="utf-8")

    # Cache-bust static assets so mobile browsers pick up fresh JS/CSS after updates.
    css_path = WEB_DIR / "style.css"
    js_path = WEB_DIR / "app.js"
    if css_path.exists():
        css_version = int(css_path.stat().st_mtime)
        html = html.replace(
            'href="/static/style.css"',
            f'href="/static/style.css?v={css_version}"',
        )
    if js_path.exists():
        js_version = int(js_path.stat().st_mtime)
        html = html.replace(
            'src="/static/app.js"',
            f'src="/static/app.js?v={js_version}"',
        )

    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/context_files")
async def get_context_files():
    try:
        selected_context: list[str] = []
        configured_context_files = mission_cfg.get("context_files")
        if isinstance(configured_context_files, str):
            configured_context_files = [configured_context_files]

        if not PROMPTS_DIR.exists():
            return {"files": [], "selected": selected_context}

        files = sorted({path.name for path in PROMPTS_DIR.rglob("*") if path.is_file()})
        own_files = _own_context_files()
        files = list(own_files) + files
        selected_context.extend(own_files)
        available_files = set(files)

        if isinstance(configured_context_files, list):
            for configured_file in configured_context_files:
                if not isinstance(configured_file, str) or not configured_file.strip():
                    continue
                if configured_file in own_files:
                    continue

                resolved_path = _resolve_config_path(str(CONFIG_PATH), configured_file)
                if (
                    resolved_path.exists()
                    and resolved_path.is_file()
                    and CONTEXT_DIR in resolved_path.parents
                ):
                    basename = resolved_path.name
                    if basename in available_files:
                        selected_context.append(basename)
                        continue

                basename = Path(configured_file).name
                matches = [f for f in files if f == basename]
                if not matches:
                    continue
                if len(matches) > 1:
                    logger.warning(
                        "Multiple context files matched configured file %s. Using %s",
                        configured_file,
                        matches[0],
                    )
                selected_context.append(matches[0])

        # Preserve selection order while removing duplicates.
        selected_context = list(dict.fromkeys(selected_context))

        return {"files": files, "selected": selected_context}
    except Exception as e:
        logger.error(f"Error getting context files: {e}")
        return {"files": [], "selected": []}


@app.get("/site")
async def get_site():
    """The configured site, for the web UI: whether to draw a map, and the
    layouts the operator can choose from."""
    if SITE is None:
        return {"type": None, "hasMap": False, "options": [], "selected": None}
    try:
        options = type(SITE).options(CONFIG_PATH)
    except Exception as e:
        logger.error(f"Error listing site options: {e}")
        options = []
    return {
        "type": SITE.type_name,
        "hasMap": SITE.has_map,
        "options": options,
        "selected": SITE.selected_option(),
    }


@app.get("/schemas")
async def get_schemas():
    try:
        schemas = list_schema_stems()
        # the config's robot, so the page starts with it rather than the first one
        configured = [schema_stem(p) for p in mission_cfg.get("schema_paths") or []]
        selected = next((s for s in configured if s in schemas), None)
        return {"schemas": schemas, "selected": selected}
    except Exception as e:
        logger.error(f"Error getting schemas: {e}")
        return {"schemas": [], "selected": None}


@app.get("/robots")
def get_robots():
    """Live roster for the fleet panel.

    Read-only mirror of the discovery service's own /robots, served on the web
    port so the UI does not need a second origin. Both read the same in-process
    registry.
    """
    if fleet_registry is None:
        return {"enabled": False, "robots": [], "discoveryPort": fleet_cfg.port}
    return {
        "enabled": True,
        "robots": robot_views(fleet_registry),
        "discoveryPort": fleet_cfg.port,
    }


@app.get("/tcp_defaults")
def get_tcp_defaults(request: Request):
    config_host = str(network_cfg.get("host", "127.0.0.1"))
    default_host = config_host
    if config_host in {"127.0.0.1", "localhost"} and request.client:
        default_host = request.client.host
    return {
        "host": default_host,
        "port": int(network_cfg.get("port", 12345)),
    }


def _map_payload(site: Site | None, plans: list[str], robot_ids=None) -> dict:
    """`mapPoints` and `visitPoints` for the web UI, when the site draws a map.

    With several plans (a fleet mission), each robot's visits are numbered
    from 1 and tagged with its `robotId`: each robot walks its own route.
    """
    if site is None or not site.has_map:
        return {}
    points: list = []
    visits: list = []
    for index, plan_xml in enumerate(plans):
        overlay = site.map_overlay(plan_xml) or {}
        points = points or overlay.get("points") or []
        for visit in overlay.get("visits") or []:
            if robot_ids is not None:
                visit["robotId"] = robot_ids[index]
            visits.append(visit)
    payload: dict = {}
    if points:
        payload["mapPoints"] = points
    if visits:
        payload["visitPoints"] = visits
    return payload


def _saved_site_data(meta: dict) -> dict:
    """A saved fleet plan's site data, including from before site plugins."""
    if isinstance(meta.get("siteData"), dict):
        return meta["siteData"]
    legacy = {
        "assigned_tree_indices": meta.get("assignedTreeIndices"),
        "assigned_aisles": meta.get("assignedAisles"),
    }
    return {k: v for k, v in legacy.items() if v is not None}


@app.get("/missions")
def list_missions():
    mission_dir = Path("logs") / "missions"
    if not mission_dir.exists():
        return {"missions": []}

    missions = []
    for request_file in mission_dir.glob("*_request.json"):
        mission_id = request_file.name.replace("_request.json", "")
        xml_file = mission_dir / f"{mission_id}_result.xml"
        site_file = next(
            (p for p in site_files(mission_dir, mission_id) if p.exists()), None
        )
        try:
            with open(request_file, "r", encoding="utf-8") as f:
                request_data = json.load(f)
            missions.append(
                {
                    "id": mission_id,
                    "prompt": request_data.get("text"),
                    "createdAt": request_file.stat().st_mtime,
                    "xmlFile": xml_file.name if xml_file.exists() else None,
                    "siteFile": site_file.name if site_file else None,
                }
            )
        except Exception as exc:
            logger.warning("Failed reading mission %s: %s", request_file, exc)

    missions.sort(key=lambda m: m.get("createdAt", 0), reverse=True)
    return {"missions": missions}


@app.get("/missions/{mission_id}")
def get_mission(mission_id: str):
    mission_dir = Path("logs") / "missions"
    xml_path = mission_dir / f"{mission_id}_result.xml"
    if not xml_path.exists():
        return {"error": "Mission not found"}

    with open(xml_path, "r", encoding="utf-8") as f:
        result = f.read()

    payload = {"result": result, "mission": {"id": mission_id}}
    payload.update(_map_payload(load_saved_site(mission_dir, mission_id), [result]))
    return payload


@app.post("/missions/{mission_id}/send")
def send_mission(
    mission_id: str, request: Request, payload: dict = Body(default={})  # type: ignore
):
    mission_dir = Path("logs") / "missions"
    xml_path = mission_dir / f"{mission_id}_result.xml"
    if not xml_path.exists():
        return {"error": "Mission not found"}

    saved_site = load_saved_site(mission_dir, mission_id)
    site_payload = saved_site.robot_payload() if saved_site else None

    spec = read_mission_spec(mission_dir / f"{mission_id}_ltl.pml")
    mission = mission_spec_payload(mission_id, *spec) if spec else None

    allocation_path = mission_dir / f"{mission_id}_allocation.json"
    if fleet_registry is not None and allocation_path.exists():
        dispatch = _resend_fleet_mission(
            mission_id, mission_dir, allocation_path, site_payload
        )
        if "error" in dispatch:
            return dispatch
        with open(xml_path, "r", encoding="utf-8") as f:
            result = f.read()
        return {"result": result, "sent": True, "dispatch": dispatch["dispatch"]}

    try:
        config_host = network_cfg.get("host", "127.0.0.1")
        tcp_host = payload.get("tcpHost") or config_host
        if tcp_host in {"127.0.0.1", "localhost"} and request.client:
            tcp_host = request.client.host
        tcp_port_raw = payload.get("tcpPort") or network_cfg.get("port", 12345)
        tcp_port = int(tcp_port_raw)
        nic = NetworkInterface(logger, tcp_host, tcp_port)
        try:
            nic.init_socket()
            nic.send_file(str(xml_path), frame2_payload(site_payload, mission))
            ack = nic.recv_ack()
        finally:
            nic.close_socket()
        if ack is not None and not ack.get("accepted", False):
            return {"error": ack.get("error") or "Robot rejected the mission"}
    except Exception as exc:
        logger.warning("TCP resend failed: %s", exc)
        return {"error": "Failed to send mission"}

    with open(xml_path, "r", encoding="utf-8") as f:
        result = f.read()

    return {"result": result, "sent": True}


def _resend_fleet_mission(
    mission_id: str, mission_dir: Path, allocation_path: Path, site_payload: Any
) -> dict:
    """Resend a saved multi-robot mission to wherever those robots are now.

    Endpoints are re-resolved from the live registry rather than reused from
    the original run -- a robot that rebooted onto a new IP still gets its tree.
    """
    from gpt_mission_planner.fleet.models import Assignment, RobotPlan

    try:
        with open(allocation_path, "r", encoding="utf-8") as f:
            allocation = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read allocation for %s: %s", mission_id, exc)
        return {"error": "Failed to read mission allocation"}

    robot_files = allocation.get("robotFiles") or {}
    plans_meta = {p["robotId"]: p for p in allocation.get("plans", [])}

    plans: list[RobotPlan] = []
    robots_by_id = {}
    missing: list[str] = []
    for robot_id, filename in robot_files.items():
        robot = fleet_registry.get(robot_id)
        if robot is None or robot.host is None:
            missing.append(robot_id)
            continue
        meta = plans_meta.get(robot_id, {})
        plans.append(
            RobotPlan(
                robot_id=robot_id,
                xml_path=str(mission_dir / filename),
                matched_schema=meta.get("schema", ""),
                assignment=Assignment(
                    robot_id=robot_id,
                    sub_mission=meta.get("subMission") or "(resend)",
                    site_data=_saved_site_data(meta),
                ),
            )
        )
        robots_by_id[robot_id] = robot

    if not plans:
        return {
            "error": "None of this mission's robots are currently online: "
            + ", ".join(sorted(missing))
        }

    results = fleet_dispatcher.dispatch(plans, robots_by_id, mission_id, site_payload)
    dispatch = [r.model_dump(mode="json") for r in results]
    for robot_id in missing:
        dispatch.append(
            {
                "robot_id": robot_id,
                "outcome": "unreachable",
                "host": "",
                "port": 0,
                "mission_id": mission_id,
                "error": "Robot is not currently registered.",
            }
        )
    return {"dispatch": dispatch}


@app.post("/missions/delete")
def delete_missions(payload: dict = Body(default={})):  # type: ignore
    mission_ids = payload.get("ids") if isinstance(payload, dict) else None
    if not isinstance(mission_ids, list) or not mission_ids:
        return {"error": "Missing mission ids"}

    mission_dir = Path("logs") / "missions"
    deleted = []
    missing = []

    for mission_id in mission_ids:
        if not isinstance(mission_id, str) or not mission_id.strip():
            continue
        mission_id = mission_id.strip()
        files = [
            mission_dir / f"{mission_id}_request.json",
            mission_dir / f"{mission_id}_result.xml",
            *site_files(mission_dir, mission_id),
            mission_dir / f"{mission_id}_ltl.pml",
        ]
        removed_any = False
        for file_path in files:
            try:
                if file_path.exists():
                    file_path.unlink()
                    removed_any = True
            except Exception as exc:
                logger.warning("Failed deleting %s: %s", file_path, exc)
        if removed_any:
            deleted.append(mission_id)
        else:
            missing.append(mission_id)

    return {"deleted": deleted, "missing": missing}


def _send_to_tcp_target(
    data: dict[str, Any], xml_path: str, payload: Any, mission_id: str
) -> dict[str, Any]:
    """Send to the host/port the request names (manual target, no robot online)."""
    tcp_host = data.get("tcpHost") or network_cfg.get("host", "127.0.0.1")
    tcp_port = int(data.get("tcpPort") or network_cfg.get("port", 12345))
    send_error = None
    nic = NetworkInterface(logger, tcp_host, tcp_port)
    try:
        nic.init_socket()
        nic.send_file(xml_path, payload)
        ack = nic.recv_ack()
        if ack is not None and not ack.get("accepted", False):
            send_error = ack.get("error") or "Robot rejected the mission."
    except OSError as exc:
        logger.warning("TCP send failed: %s", exc)
        send_error = str(exc)
    finally:
        nic.close_socket()
    return {
        "robot_id": f"{tcp_host}:{tcp_port}",
        "outcome": "unreachable" if send_error else "dispatched",
        "host": tcp_host,
        "port": tcp_port,
        "mission_id": mission_id,
        "error": send_error,
    }


@app.post("/generate")
async def generate(request: str = Form(...), file: UploadFile = File(None)):
    async def _generate():
        now = time.time()
        data = json.loads(request)
        logger.debug("Generate request: %s", json.dumps(data, ensure_ascii=False))
        text = data.get("text")
        log_entry = {
            "timestamp": now,
            "request": request,
        }

        save_mission = data.get("saveMission", data.get("saveAudio", True))
        if isinstance(save_mission, str):
            save_mission = save_mission.lower() == "true"

        mission_id = f"{int(now)}_{uuid.uuid4().hex[:8]}"

        if file:
            audio_data = await file.read()
            suffix = _infer_audio_suffix(file)
            temp_fd, temp_path = tempfile.mkstemp(suffix=suffix)
            try:
                with os.fdopen(temp_fd, "wb") as temp_file:
                    temp_file.write(audio_data)
                    temp_file.flush()

                mp3_path = _convert_to_mp3(temp_path)
                try:
                    transcript = transcribe(mp3_path)
                finally:
                    if mp3_path != temp_path and os.path.exists(mp3_path):
                        os.remove(mp3_path)
                    yield json.dumps({"stt": transcript}) + "\n"

                if save_mission:
                    log_fname = f"{mission_id}_{Path(temp_path).name}"
                    log_path = Path("logs") / "audio" / log_fname
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(temp_path, log_path)
            finally:
                if os.path.exists(temp_path):
                    os.remove(temp_path)

            if not transcript or not transcript.strip():
                yield json.dumps({"error": "No speech detected"}) + "\n"
                return

            text = transcript
            if save_mission:
                log_entry["audioFile"] = log_fname

        if not text:
            yield json.dumps({"error": "Missing text input"}) + "\n"
            return

        if text:
            data["text"] = text

        context_files: list[str] = []
        context_vars: dict | None = None
        site = SITE

        ltl: bool = bool(validation_cfg.get("ltl_enabled", False))
        spin_path: str = str(verification_cfg.get("spin_path", ""))
        example_runs: int = int(verification_cfg.get("example_runs", 5))
        if verification_cfg.get("human_review", False):
            # review prompts on stdin, which would block the web request
            logger.warning(
                "planner.formal_verification.human_review is CLI-only. Using the LLM arbiter."
            )

        try:
            if "contextFiles" in data:
                # Handle contextFiles as a list of filenames
                requested_files = data["contextFiles"]
                if isinstance(requested_files, str):
                    requested_files = [requested_files]

                own_files = _own_context_files()
                for filename in requested_files:
                    if not filename:
                        continue

                    if filename in own_files:
                        context_files.append(str(own_files[filename]))
                        continue

                    if "/" in filename or "\\" in filename:
                        candidate_path = (CONTEXT_DIR / filename).resolve()
                        if (
                            candidate_path.exists()
                            and candidate_path.is_file()
                            and CONTEXT_DIR in candidate_path.parents
                        ):
                            context_files.append(str(candidate_path))
                        else:
                            logger.warning(
                                f"Requested context file not found: {filename}"
                            )
                        continue

                    matches = [p for p in PROMPTS_DIR.rglob(filename) if p.is_file()]
                    if not matches:
                        logger.warning(f"Requested context file not found: {filename}")
                        continue
                    if len(matches) > 1:
                        logger.warning(
                            "Multiple context files matched %s. Using %s",
                            filename,
                            matches[0],
                        )
                    context_files.append(str(matches[0].resolve()))

            else:
                context_files.extend(
                    str(_resolve_config_path(str(CONFIG_PATH), f))
                    for f in mission_cfg.get("context_files", [])
                )

            # another layout of the configured site, picked in the web UI
            # ("farmPolygonFile" is what the UI sent before site plugins)
            requested_option = data.get("siteOption", data.get("farmPolygonFile"))
            requested_option = (
                requested_option.strip() if isinstance(requested_option, str) else ""
            )
            if requested_option and site is not None:
                try:
                    site = site.with_option(requested_option, CONFIG_PATH, logger)
                except ValueError as exc:
                    logger.warning("Invalid site option %s: %s", requested_option, exc)
                    yield (
                        json.dumps(
                            {"error": f"Invalid site selection: {requested_option}"}
                        )
                        + "\n"
                    )
                    return
                logger.debug("Using site option %s", requested_option)

            lint_xml = data.get("lintXml", validation_cfg.get("lint_xml", True))
            if ltl and not spin_path:
                ltl = False
                logger.warning(
                    "No spin configuration found. Proceeding without formal verification..."
                )

            # Fleet mode plans against every eligible robot's schema at once,
            # deduplicated so two robots on the same platform contribute one
            # copy of the XSD to the prompt.
            target_mode = str(data.get("targetMode") or "").strip().lower()
            fleet_robots = []
            if fleet_registry is not None and target_mode != "manual":
                fleet_robots = eligible_robots(fleet_registry, fleet_cfg)
                requested_ids = data.get("robotIds")
                if isinstance(requested_ids, list) and requested_ids:
                    wanted = {str(i) for i in requested_ids}
                    fleet_robots = [r for r in fleet_robots if r.robot_id in wanted]

            if fleet_robots:
                schema_paths = list(
                    dict.fromkeys(schema_path(r.schema_name) for r in fleet_robots)
                )
            elif data.get("schema"):
                schema_paths = [f"schemas/{data['schema']}.xsd"]
            else:
                schema_paths = list(mission_cfg.get("schema_paths", []))

            planner_config = MissionPlannerConfig(
                token_path=config_yaml["auth"]["token_env_file"],
                schema_paths=schema_paths,
                lint_xml=lint_xml,
                max_retries=int(planner_cfg["retries"]["max"]),
                max_tokens=int(generation_cfg["max_tokens"]),
                reasoning_effort=str(generation_cfg.get("reasoning_effort", "high")),
                ltl=ltl,
                spin_path=spin_path,
                example_runs=example_runs,
                log_directory=mission_cfg["log_directory"],
                model_routing=ModelRoutingConfig.from_config(
                    routing_cfg, endpoints_cfg, logger
                ),
                system_prompt=SYSTEM_PROMPT,
            )

            mp = MissionPlanner(
                planner_config,
                context_files,
                site,
                logger,
                context_vars,
            )
        except yaml.YAMLError as exc:
            logger.error(f"Improper YAML config: {exc}")

        site_payload = mp.site_payload()
        mission = None
        fleet_payload = None
        plan_files: list[tuple[str, str]] = []

        if len(fleet_robots) > 1:
            logger.info(
                "Planning across %d robot(s): %s",
                len(fleet_robots),
                ", ".join(f"{r.robot_id} ({r.schema_name})" for r in fleet_robots),
            )
            try:
                fleet_result = mp.run_fleet(text, fleet_robots, mission_id)
            except Exception as exc:
                logger.error("Fleet planning failed: %s", exc)
                yield json.dumps({"error": f"Fleet planning failed: {exc}"}) + "\n"
                return

            if not fleet_result.plans:
                reason = (
                    fleet_result.allocation.unassigned_reason
                    or "No robot could be given a valid plan."
                )
                yield json.dumps({"error": reason}) + "\n"
                return

            dispatch_results = fleet_dispatcher.dispatch(
                fleet_result.plans,
                {r.robot_id: r for r in fleet_robots},
                mission_id,
                site_payload,
            )

            plans_payload = []
            for plan in fleet_result.plans:
                with open(plan.xml_path, "r") as f:
                    plan_xml = f.read()
                plan_files.append((plan.robot_id, plan_xml))
                plans_payload.append(
                    {
                        "robotId": plan.robot_id,
                        "schema": plan.matched_schema,
                        "subMission": plan.assignment.sub_mission,
                        "siteData": plan.assignment.site_data,
                        "rationale": plan.assignment.rationale,
                        "xml": plan_xml,
                    }
                )

            # The first plan keeps `result` populated for anything still
            # expecting the single-robot response shape.
            result = plans_payload[0]["xml"]
            map_payload = _map_payload(
                site,
                [xml for _, xml in plan_files],
                [robot_id for robot_id, _ in plan_files],
            )
            fleet_payload = {
                "plans": plans_payload,
                "dispatch": [d.model_dump(mode="json") for d in dispatch_results],
                "failures": fleet_result.failures,
                "unassignedReason": fleet_result.allocation.unassigned_reason,
            }
        else:
            file_xml_out = mp.run(text)
            if file_xml_out is None:
                yield json.dumps(
                    {
                        "error": "Mission did not pass verification; "
                        "nothing was sent to the robot."
                    }
                ) + "\n"
                return
            with open(file_xml_out, "r") as f:
                result = f.read()

            map_payload = _map_payload(site, [result])

            mission = planner_mission_payload(mp, mission_id)
            payload = frame2_payload(site_payload, mission)

            if len(fleet_robots) == 1:
                # one robot online: send the verified mission to its endpoint
                dispatch = fleet_dispatcher.dispatch_one(
                    fleet_robots[0], file_xml_out, mission_id, payload
                )
                dispatch_payload = dispatch.model_dump(mode="json")
            else:
                dispatch_payload = _send_to_tcp_target(
                    data, file_xml_out, payload, mission_id
                )

            # Previously a failed send was logged and the UI still reported
            # success; surface it instead.
            fleet_payload = {
                "plans": [],
                "dispatch": [dispatch_payload],
                "failures": {},
                "unassignedReason": None,
            }

        log_entry["response"] = result

        mission_meta = None
        if save_mission:
            mission_dir = Path("logs") / "missions"
            mission_dir.mkdir(parents=True, exist_ok=True)

            request_path = mission_dir / f"{mission_id}_request.json"
            with open(request_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)

            xml_path = mission_dir / f"{mission_id}_result.xml"
            with open(xml_path, "w", encoding="utf-8") as f:
                f.write(result)

            # One file per robot so a fleet mission can be resent later.
            robot_files: dict[str, str] = {}
            for robot_id, plan_xml in plan_files:
                robot_path = mission_dir / f"{mission_id}_{robot_id}_result.xml"
                with open(robot_path, "w", encoding="utf-8") as f:
                    f.write(plan_xml)
                robot_files[robot_id] = robot_path.name

            allocation_file = None
            if fleet_payload and fleet_payload["plans"]:
                allocation_path = mission_dir / f"{mission_id}_allocation.json"
                with open(allocation_path, "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "missionId": mission_id,
                            "prompt": text,
                            "plans": [
                                {k: v for k, v in plan.items() if k != "xml"}
                                for plan in fleet_payload["plans"]
                            ],
                            "robotFiles": robot_files,
                        },
                        f,
                        indent=2,
                    )
                allocation_file = allocation_path.name

            # the goal spec, so that a resend sends the same one
            if mission is not None:
                write_mission_spec(mission_dir / f"{mission_id}_ltl.pml", mission)

            site_path = save_site(site, mission_dir, mission_id)

            log_entry["mission"] = {
                "id": mission_id,
                "requestFile": request_path.name,
                "xmlFile": xml_path.name,
                "siteFile": site_path.name if site_path else None,
                "allocationFile": allocation_file,
            }
            mission_meta = {
                "id": mission_id,
                "prompt": text,
                "createdAt": now,
                "xmlFile": xml_path.name,
                "siteFile": site_path.name if site_path else None,
                "allocationFile": allocation_file,
                "robotFiles": robot_files,
            }

        os.makedirs("logs", exist_ok=True)
        with open("logs/requests.log", "a") as f:
            f.write(json.dumps(log_entry) + "\n")

        payload = {"result": result}
        payload.update(map_payload)
        if mission_meta:
            payload["mission"] = mission_meta
        if fleet_payload:
            payload["fleet"] = fleet_payload
        yield json.dumps(payload) + "\n"

    return StreamingResponse(
        _generate(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )
