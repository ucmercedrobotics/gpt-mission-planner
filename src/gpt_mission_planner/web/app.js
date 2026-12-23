const schemaSelect = document.getElementById("schema");
const contextSelect = document.getElementById("context");
const siteSelect = document.getElementById("site");
const siteRow = document.getElementById("siteRow");
const promptInput = document.getElementById("prompt");
let sttOutput = null;
const resultOutput = document.getElementById("result");
const lintXmlCheckbox = document.getElementById("lintXml");
const saveMissionCheckbox = document.getElementById("saveMission");
const tcpHostInput = document.getElementById("tcpHost");
const tcpPortInput = document.getElementById("tcpPort");
const debugModeCheckbox = document.getElementById("debugMode");
const micBtn = document.getElementById("micBtn");
const statusEl = document.getElementById("status");
const settingsBtn = document.getElementById("settingsBtn");
const settingsPanel = document.getElementById("settingsPanel");
const settingsWrapper = document.querySelector(".settings-wrapper");
const missionsBtn = document.getElementById("missionsBtn");
const missionsPanel = document.getElementById("missionsPanel");
const missionsWrapper = document.querySelector(".missions-wrapper");
const sttContainer = document.getElementById("sttContainer");
const sttTemplate = document.getElementById("sttTemplate");
const xmlToast = document.getElementById("xmlToast");
const xmlToastClose = document.getElementById("xmlToastClose");
const debugCard = document.getElementById("debugCard");
const mapEl = document.getElementById("map");
const audioCaptureInput = document.getElementById("audioCapture");
const savedMissionsSelect = document.getElementById("savedMissions");
const loadSavedMissionBtn = document.getElementById("loadSavedMission");
const sendSavedMissionBtn = document.getElementById("sendSavedMission");
const clearSavedMissionBtn = document.getElementById("clearSavedMission");
const clearAllMissionsBtn = document.getElementById("clearAllMissions");
const targetModeSelect = document.getElementById("targetMode");
const targetModeRow = document.getElementById("targetModeRow");
const schemaRow = document.getElementById("schemaRow");
const tcpHostRow = document.getElementById("tcpHostRow");
const tcpPortRow = document.getElementById("tcpPortRow");
const fleetCard = document.getElementById("fleetCard");
const fleetList = document.getElementById("fleetList");
const fleetSummary = document.getElementById("fleetSummary");
const fleetEmpty = document.getElementById("fleetEmpty");

let recording = false;
let mediaRecorder = null;
let audioChunks = [];
let recordingStartedAt = 0;
let debugEnabled = false;
let mapInstance = null;
let mapHullLayer = null;
let mapVisitLayer = null;
let activeBaseLayer = "Satellite";
let lastFitBounds = null;
let mapResizeTimer = null;
let fleetEnabled = false;
let fleetEligibleCount = 0;
let fleetPollTimer = null;
const fleetPollIntervalMs = 3000;

const defaultFetchTimeoutMs = 10000;

const sleep = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms));

const fetchWithTimeout = async (url, options = {}, timeoutMs = defaultFetchTimeoutMs) => {
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, {
      ...options,
      signal: controller.signal,
    });
  } finally {
    window.clearTimeout(timeoutId);
  }
};

const fetchJson = async (
  url,
  options = {},
  { timeoutMs = defaultFetchTimeoutMs, retries = 1, retryDelayMs = 350 } = {}
) => {
  let lastError = null;
  for (let attempt = 0; attempt <= retries; attempt += 1) {
    try {
      const response = await fetchWithTimeout(url, options, timeoutMs);
      if (!response.ok) {
        const error = new Error(`HTTP ${response.status}`);
        error.status = response.status;
        throw error;
      }
      return await response.json();
    } catch (error) {
      lastError = error;
      const status = Number(error?.status);
      const canRetryHttp = Number.isFinite(status) && status >= 500;
      const canRetryNetwork = error?.name === "AbortError" || !Number.isFinite(status);
      const shouldRetry = attempt < retries && (canRetryHttp || canRetryNetwork);
      if (!shouldRetry) {
        throw error;
      }
      await sleep(retryDelayMs * (attempt + 1));
    }
  }
  throw lastError || new Error("Request failed");
};

const savedMissionKey = "gpt-mission-planner.savedMissions";

const clearMapOverlays = () => {
  if (mapHullLayer && mapInstance) {
    mapInstance.removeLayer(mapHullLayer);
    mapHullLayer = null;
  }
  if (mapVisitLayer) {
    mapVisitLayer.clearLayers();
  }
};

const normalizeGpsPoints = (raw) => {
  if (!raw) return [];
  let data = raw;
  if (typeof data === "string") {
    try {
      data = JSON.parse(data);
    } catch (err) {
      return [];
    }
  }

  const points = [];
  const pushPoint = (candidate) => {
    if (!candidate) return;
    if (Array.isArray(candidate) && candidate.length >= 2) {
      const lon = Number(candidate[0]);
      const lat = Number(candidate[1]);
      if (Number.isFinite(lat) && Number.isFinite(lon)) {
        points.push({ lat, lon });
      }
      return;
    }

    const lat = Number(candidate.lat ?? candidate.latitude);
    const lon = Number(candidate.lon ?? candidate.longitude);
    if (Number.isFinite(lat) && Number.isFinite(lon)) {
      points.push({ lat, lon });
      return;
    }

    const coords = candidate.coordinates || candidate.geometry?.coordinates;
    if (Array.isArray(coords) && coords.length >= 2) {
      const lonFromCoords = Number(coords[0]);
      const latFromCoords = Number(coords[1]);
      if (Number.isFinite(latFromCoords) && Number.isFinite(lonFromCoords)) {
        points.push({ lat: latFromCoords, lon: lonFromCoords });
      }
    }
  };

  if (Array.isArray(data)) {
    data.forEach((item) => pushPoint(item));
  } else if (Array.isArray(data.points)) {
    data.points.forEach((item) => pushPoint(item));
  } else if (Array.isArray(data.features)) {
    data.features.forEach((feature) => pushPoint(feature));
  } else if (data.geometry || data.coordinates) {
    pushPoint(data);
  }

  return points;
};

const convexHull = (points) => {
  if (!points || points.length < 3) return points || [];
  const sorted = [...points].sort((a, b) => {
    if (a.lon === b.lon) return a.lat - b.lat;
    return a.lon - b.lon;
  });

  const cross = (o, a, b) =>
    (a.lon - o.lon) * (b.lat - o.lat) - (a.lat - o.lat) * (b.lon - o.lon);

  const lower = [];
  for (const p of sorted) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) {
      lower.pop();
    }
    lower.push(p);
  }

  const upper = [];
  for (let i = sorted.length - 1; i >= 0; i -= 1) {
    const p = sorted[i];
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) {
      upper.pop();
    }
    upper.push(p);
  }

  upper.pop();
  lower.pop();
  return lower.concat(upper);
};

const drawGpsHull = (rawPoints) => {
  if (!mapInstance || !window.L) return;
  const points = normalizeGpsPoints(rawPoints);
  if (!points.length) return;

  clearMapOverlays();

  const hull = convexHull(points);
  if (hull.length >= 3) {
    mapHullLayer = window.L.polygon(
      hull.map((p) => [p.lat, p.lon]),
      {
        color: "#ff7a00",
        weight: 2,
        fill: false,
      }
    ).addTo(mapInstance);
  }

  mapInstance.invalidateSize();
  if (points.length === 1) {
    mapInstance.setView([points[0].lat, points[0].lon], 20);
    return;
  }
  const fitPoints = hull.length >= 3 ? hull : points;
  const bounds = window.L.latLngBounds(fitPoints.map((p) => [p.lat, p.lon]));
  rememberAndFitBounds(bounds);
};

const getMapFitPadding = () => {
  const basePadding = 24;
  return {
    topLeft: window.L.point(basePadding, basePadding),
    bottomRight: window.L.point(basePadding, basePadding),
  };
};

const fitMapToBounds = (bounds, { animate = true } = {}) => {
  if (!mapInstance || !window.L || !bounds || !bounds.isValid()) return;
  const maxZoom = activeBaseLayer === "Satellite" ? 19 : 20;
  const padding = getMapFitPadding();
  mapInstance.fitBounds(bounds, {
    maxZoom,
    animate,
    paddingTopLeft: padding.topLeft,
    paddingBottomRight: padding.bottomRight,
  });
};

const rememberAndFitBounds = (bounds) => {
  lastFitBounds = bounds;
  fitMapToBounds(bounds);
};

const scheduleFitToLastBounds = () => {
  if (!lastFitBounds || !mapInstance) return;
  if (mapResizeTimer) {
    window.clearTimeout(mapResizeTimer);
  }
  mapResizeTimer = window.setTimeout(() => {
    mapInstance.invalidateSize();
    fitMapToBounds(lastFitBounds, { animate: false });
  }, 150);
};

const drawVisitPins = (visitPoints) => {
  if (!mapInstance || !window.L || !visitPoints || !visitPoints.length) return;
  if (!mapVisitLayer) {
    mapVisitLayer = window.L.layerGroup().addTo(mapInstance);
  }

  mapVisitLayer.clearLayers();

  visitPoints.forEach((point) => {
    const order = Number(point.order);
    const lat = Number(point.lat);
    const lon = Number(point.lon);
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
    const label = Number.isFinite(order) ? String(order) : "";
    const marker = window.L.marker([lat, lon], {
      icon: window.L.divIcon({
        className: "visit-pin",
        html: `<span>${label}</span>`,
        iconSize: [26, 26],
        iconAnchor: [13, 13],
      }),
      interactive: false,
    });
    marker.addTo(mapVisitLayer);
  });
};

const getSelectedMissionIds = () => {
  if (!savedMissionsSelect) return [];
  return Array.from(savedMissionsSelect.selectedOptions)
    .map((option) => option.value)
    .filter(Boolean);
};

const loadSavedMission = async () => {
  if (!savedMissionsSelect) return;
  const missionIds = getSelectedMissionIds();
  if (!missionIds.length) return;
  if (missionIds.length > 1) {
    setStatus("Select a single mission to load");
    return;
  }
  const missionId = missionIds[0];
  setStatus("Loading saved mission...");
  try {
    const payload = await fetchJson(`/missions/${encodeURIComponent(missionId)}`);
    if (payload.error) {
      setStatus(payload.error);
      return;
    }
    if (payload.result && resultOutput) {
      resultOutput.value = payload.result;
    }
    if (payload.mapPoints) {
      drawGpsHull(payload.mapPoints);
    }
    if (payload.visitPoints) {
      drawVisitPins(payload.visitPoints);
    }
    setStatus("Saved mission loaded");
  } catch (err) {
    setStatus("Failed to load saved mission");
  }
};

const sendSavedMission = async () => {
  if (!savedMissionsSelect) return;
  const missionIds = getSelectedMissionIds();
  if (!missionIds.length) return;
  if (missionIds.length > 1) {
    setStatus("Select a single mission to send");
    return;
  }
  const missionId = missionIds[0];
  setStatus("Sending saved mission...");
  try {
    const payload = await fetchJson(
      `/missions/${encodeURIComponent(missionId)}/send`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          tcpHost: tcpHostInput ? tcpHostInput.value.trim() || null : null,
          tcpPort: tcpPortInput ? tcpPortInput.value.trim() || null : null,
        }),
      },
      { retries: 0 }
    );
    if (payload.error) {
      setStatus(payload.error);
      return;
    }
    if (payload.result && resultOutput) {
      resultOutput.value = payload.result;
      if (debugEnabled) {
        setToastVisible(true);
      }
    }
    setStatus("Mission sent to robot");
  } catch (err) {
    setStatus("Failed to send mission");
  }
};

const setStatus = (text) => {
  if (!statusEl) return;
  statusEl.textContent = text;
};

const loadSavedMissions = () => {
  try {
    const raw = localStorage.getItem(savedMissionKey);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch (err) {
    return [];
  }
};

const selectSavedMissions = (ids) => {
  if (!savedMissionsSelect) return;
  const idSet = new Set((ids || []).filter(Boolean));
  Array.from(savedMissionsSelect.options).forEach((option) => {
    if (!option.value) {
      option.selected = false;
      return;
    }
    option.selected = idSet.has(option.value);
  });
};

const mergeMissionLists = (existing, incoming) => {
  const merged = new Map();
  existing.forEach((mission) => {
    if (mission && mission.id) {
      merged.set(mission.id, { ...mission });
    }
  });
  incoming.forEach((mission) => {
    if (!mission || !mission.id) return;
    const current = merged.get(mission.id);
    if (!current || (mission.createdAt || 0) >= (current.createdAt || 0)) {
      merged.set(mission.id, { ...current, ...mission });
      return;
    }
    merged.set(mission.id, { ...mission, ...current });
  });
  return Array.from(merged.values()).sort(
    (a, b) => (b.createdAt || 0) - (a.createdAt || 0)
  );
};

const hydrateSavedMissionsFromServer = async () => {
  try {
    const payload = await fetchJson("/missions", {}, { retries: 1 });
    const missions = Array.isArray(payload.missions) ? payload.missions : [];
    if (!missions.length) return;
    const merged = mergeMissionLists(loadSavedMissions(), missions).slice(0, 25);
    localStorage.setItem(savedMissionKey, JSON.stringify(merged));
    populateSavedMissions();
  } catch (err) {
    // Ignore hydration errors to avoid breaking the UI.
  }
};

const saveMissionToStorage = (mission) => {
  if (!mission || !mission.id) return;
  const missions = loadSavedMissions();
  const existingIndex = missions.findIndex((item) => item.id === mission.id);
  if (existingIndex >= 0) {
    missions[existingIndex] = mission;
  } else {
    missions.unshift(mission);
  }
  const trimmed = missions.slice(0, 25);
  localStorage.setItem(savedMissionKey, JSON.stringify(trimmed));
};

const clearSavedMission = async () => {
  if (!savedMissionsSelect) return;
  const missionIds = getSelectedMissionIds();
  if (!missionIds.length) return;
  setStatus("Clearing saved missions...");
  try {
    const payload = await fetchJson(
      "/missions/delete",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: missionIds }),
      },
      { retries: 0 }
    );
    if (payload.error) {
      setStatus(payload.error);
      return;
    }
    const removed = new Set([...(payload.deleted || []), ...(payload.missing || [])]);
    const missions = loadSavedMissions().filter((item) => !removed.has(item.id));
    localStorage.setItem(savedMissionKey, JSON.stringify(missions));
    populateSavedMissions();
    const removedCount = removed.size;
    setStatus(
      `Cleared ${removedCount} saved mission${removedCount === 1 ? "" : "s"}`
    );
  } catch (err) {
    setStatus("Failed to clear saved missions");
  }
};

const clearAllMissions = async () => {
  if (!savedMissionsSelect) return;
  const missions = loadSavedMissions();
  if (!missions.length) return;
  const confirmed = window.confirm(
    "Clear all saved missions? This will remove them from the server logs."
  );
  if (!confirmed) return;
  const missionIds = missions.map((mission) => mission.id).filter(Boolean);
  if (!missionIds.length) return;
  setStatus("Clearing all saved missions...");
  try {
    const payload = await fetchJson(
      "/missions/delete",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: missionIds }),
      },
      { retries: 0 }
    );
    if (payload.error) {
      setStatus(payload.error);
      return;
    }
    localStorage.setItem(savedMissionKey, JSON.stringify([]));
    populateSavedMissions();
    setStatus("Cleared all saved missions");
  } catch (err) {
    setStatus("Failed to clear saved missions");
  }
};

const populateSavedMissions = () => {
  if (!savedMissionsSelect) return;
  const missions = loadSavedMissions();
  savedMissionsSelect.innerHTML = "";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = missions.length ? "Select a mission" : "No saved missions";
  savedMissionsSelect.appendChild(placeholder);
  missions.forEach((mission) => {
    const option = document.createElement("option");
    option.value = mission.id;
    const promptLabel = mission.prompt ? mission.prompt.replace(/\s+/g, " ").trim() : mission.id;
    const dateLabel = mission.createdAt
      ? new Date(mission.createdAt * 1000).toLocaleString()
      : "";
    option.textContent = dateLabel ? `${dateLabel} — ${promptLabel.slice(0, 64)}` : promptLabel.slice(0, 64);
    savedMissionsSelect.appendChild(option);
  });
};

const setHidden = (element, hidden) => {
  if (!element) return;
  element.hidden = hidden;
  element.classList.toggle("is-hidden", hidden);
};

const isHidden = (element) => !element || element.hidden || element.classList.contains("is-hidden");

const setPanelOpen = (panel, button, open) => {
  if (!panel || !button) return;
  setHidden(panel, !open);
  button.setAttribute("aria-expanded", open ? "true" : "false");
};

const togglePanel = (panel, button) => {
  if (!panel || !button) return;
  setPanelOpen(panel, button, isHidden(panel));
};

const fetchSchemas = async () => {
  if (!schemaSelect) return;
  try {
    const currentSelection = schemaSelect.value || "";
    const data = await fetchJson("/schemas", {}, { retries: 1 });
    schemaSelect.innerHTML = "";
    data.schemas.forEach((schema) => {
      const option = document.createElement("option");
      option.value = schema;
      option.textContent = schema;
      schemaSelect.appendChild(option);
    });
    const hasOption = (value) => Array.from(schemaSelect.options).some((o) => o.value === value);
    if (currentSelection && hasOption(currentSelection)) {
      schemaSelect.value = currentSelection;
    } else if (data.selected && hasOption(data.selected)) {
      schemaSelect.value = data.selected;
    }
  } catch (err) {
    setStatus("Failed to load schemas");
  }
};

const fetchContextFiles = async () => {
  if (!contextSelect) return;
  try {
    const currentSelections = getSelectedContext();
    const data = await fetchJson("/context_files", {}, { retries: 1 });
    const files = Array.isArray(data.files) ? data.files : [];
    const serverSelected = Array.isArray(data.selected)
      ? data.selected.filter((item) => typeof item === "string")
      : typeof data.selected === "string" && data.selected
      ? [data.selected]
      : [];
    const selected = currentSelections.length > 0 ? currentSelections : serverSelected;

    contextSelect.innerHTML = "";

    if (!files.length) {
      const emptyOption = document.createElement("option");
      emptyOption.value = "";
      emptyOption.textContent = "No context files available";
      emptyOption.disabled = true;
      contextSelect.appendChild(emptyOption);
      return;
    }

    files.forEach((file) => {
      const option = document.createElement("option");
      option.value = file;
      option.textContent = file;
      option.selected = selected.includes(file);
      contextSelect.appendChild(option);
    });
  } catch (err) {
    setStatus("Failed to load context files");
  }
};

// The configured site plugin decides whether there is a map to draw and which
// layouts the operator can pick. Without a site the page is a plain planner.
const showSite = (site) => {
  const hasMap = Boolean(site && site.hasMap);
  if (mapEl) mapEl.hidden = !hasMap;
  document.body.classList.toggle("no-map", !hasMap);
  if (siteRow) {
    const options = site && Array.isArray(site.options) ? site.options : [];
    siteRow.hidden = !options.length;
  }
  if (hasMap && !mapInstance) {
    initLeafletMap();
  }
};

const fetchSite = async () => {
  try {
    const data = await fetchJson("/site", {}, { retries: 2, timeoutMs: 12000 });
    showSite(data);
    if (!siteSelect) return;
    const options = Array.isArray(data.options) ? data.options : [];
    const selected = typeof data.selected === "string" ? data.selected : "";
    const currentSelection = siteSelect.value?.trim() || "";

    siteSelect.innerHTML = "";

    const defaultOption = document.createElement("option");
    defaultOption.value = "";
    defaultOption.textContent = "Config default";
    siteSelect.appendChild(defaultOption);

    options.forEach((file) => {
      const option = document.createElement("option");
      option.value = file;
      option.textContent = file;
      siteSelect.appendChild(option);
    });

    const preferredSelection =
      (currentSelection && options.includes(currentSelection) && currentSelection) ||
      (selected && options.includes(selected) && selected) ||
      "";

    if (preferredSelection) {
      siteSelect.value = preferredSelection;
    }
  } catch (err) {
    setStatus("Failed to load site");
  }
};

const fetchTcpDefaults = async () => {
  try {
    const data = await fetchJson("/tcp_defaults", {}, { retries: 1 });
    if (tcpHostInput && data.host && !tcpHostInput.value.trim()) {
      tcpHostInput.value = String(data.host);
    }
    if (tcpPortInput && data.port && !tcpPortInput.value.trim()) {
      tcpPortInput.value = String(data.port);
    }
  } catch (err) {
    // ignore
  }
};

const getSelectedContext = () => {
  if (!contextSelect) return [];
  return Array.from(contextSelect.selectedOptions || [])
    .map((option) => option.value.trim())
    .filter(Boolean);
};

const getSelectedSiteOption = () => {
  if (!siteSelect || (siteRow && siteRow.hidden)) return null;
  const value = siteSelect.value?.trim();
  return value || null;
};

const setMicState = (state) => {
  if (!micBtn) return;
  micBtn.classList.remove("mic-idle", "mic-recording", "mic-loading");
  if (state) {
    micBtn.classList.add(state);
  }
};

const hasPromptText = () => Boolean(promptInput && promptInput.value.trim());

const updateMicButtonMode = () => {
  if (!micBtn) return;
  const hasText = hasPromptText();
  micBtn.classList.toggle("has-text", hasText);
  micBtn.setAttribute("aria-label", hasText ? "Send mission" : "Start recording");
  if (!recording) {
    micBtn.setAttribute("aria-pressed", "false");
  }
};

const canUseLiveRecording = () => {
  const hasMediaDevices = Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const hasMediaRecorder = typeof window.MediaRecorder !== "undefined";
  return hasMediaDevices && hasMediaRecorder;
};

const promptNativeAudioCapture = () => {
  if (!audioCaptureInput) {
    setStatus("Microphone unavailable on this browser");
    return;
  }
  audioCaptureInput.value = "";
  audioCaptureInput.click();
};

const autoGrowPrompt = () => {
  if (!promptInput) return;
  promptInput.style.height = "auto";
  promptInput.style.height = `${promptInput.scrollHeight}px`;
};

const mountSttOutput = () => {
  if (!sttContainer || !sttTemplate || sttContainer.childElementCount > 0) return;
  sttContainer.appendChild(sttTemplate.content.cloneNode(true));
  sttOutput = document.getElementById("stt");
};

const unmountSttOutput = () => {
  if (!sttContainer) return;
  sttContainer.innerHTML = "";
  sttOutput = null;
};

const setDebugVisibility = (enabled) => {
  debugEnabled = Boolean(enabled);
  if (debugEnabled) {
    setHidden(debugCard, false);
    mountSttOutput();
    return;
  }
  unmountSttOutput();
  setHidden(debugCard, true);
  setHidden(xmlToast, true);
};

const setToastVisible = (visible) => {
  setHidden(xmlToast, !visible);
};

const targetMode = () => (targetModeSelect ? targetModeSelect.value : "manual");

const applyTargetMode = () => {
  const manual = targetMode() === "manual";
  // In fleet mode the schema comes from whichever robots answered, and the
  // address comes from their registration -- neither is the operator's to pick.
  if (schemaRow) schemaRow.hidden = !manual;
  if (tcpHostRow) tcpHostRow.hidden = !manual;
  if (tcpPortRow) tcpPortRow.hidden = !manual;
};

// The Target choice only exists when the server runs fleet discovery; without
// it every mission goes to the manual host / port (network.tcp in the config).
const showTargetChoice = (enabled) => {
  if (targetModeRow) targetModeRow.hidden = !enabled;
  if (!enabled && targetModeSelect && targetModeSelect.value !== "manual") {
    targetModeSelect.value = "manual";
    applyTargetMode();
  }
};

const formatLastSeen = (seconds) => {
  if (seconds === null || seconds === undefined) return "never";
  if (seconds < 1) return "just now";
  if (seconds < 60) return `${Math.round(seconds)}s ago`;
  return `${Math.round(seconds / 60)}m ago`;
};

const renderFleet = (robots) => {
  if (!fleetList) return;
  fleetList.innerHTML = "";

  robots.forEach((robot) => {
    const item = document.createElement("li");
    item.className = `fleet-item fleet-${robot.liveness}`;

    const dot = document.createElement("span");
    dot.className = "fleet-dot";
    dot.title = robot.liveness;

    const main = document.createElement("div");
    main.className = "fleet-main";

    const name = document.createElement("span");
    name.className = "fleet-name";
    name.textContent = robot.name || robot.robot_id;

    const meta = document.createElement("span");
    meta.className = "fleet-meta";
    const bits = [robot.schema, `${robot.host || "?"}:${robot.port}`, robot.status];
    if (robot.battery_pct !== null && robot.battery_pct !== undefined) {
      bits.push(`${Math.round(robot.battery_pct * 100)}%`);
    }
    bits.push(formatLastSeen(robot.last_seen_s_ago));
    meta.textContent = bits.join(" · ");

    main.appendChild(name);
    main.appendChild(meta);

    const badge = document.createElement("span");
    badge.className = robot.eligible ? "fleet-badge fleet-badge-ok" : "fleet-badge";
    if (robot.eligible) {
      badge.textContent = "ready";
    } else if (!robot.schema_known) {
      badge.textContent = "unknown schema";
      badge.title = `The planner has no schemas/${robot.schema}.xsd`;
    } else if (robot.liveness !== "online") {
      badge.textContent = robot.liveness;
    } else {
      badge.textContent = robot.status;
    }

    item.appendChild(dot);
    item.appendChild(main);
    item.appendChild(badge);

    if (robot.schema_matches === false) {
      item.title = "This robot's copy of the schema differs from the planner's.";
      item.classList.add("fleet-schema-drift");
    }

    fleetList.appendChild(item);
  });

  if (fleetEmpty) fleetEmpty.hidden = robots.length > 0;
  if (fleetSummary) {
    fleetSummary.textContent = robots.length
      ? `${fleetEligibleCount} of ${robots.length} ready`
      : "";
  }
};

const fetchFleet = async () => {
  try {
    const data = await fetchJson("/robots", {}, { retries: 0, timeoutMs: 4000 });
    fleetEnabled = Boolean(data.enabled);
    showTargetChoice(fleetEnabled);
    const robots = Array.isArray(data.robots) ? data.robots : [];
    fleetEligibleCount = robots.filter((r) => r.eligible).length;
    if (fleetCard) fleetCard.hidden = !fleetEnabled;
    if (fleetEnabled) renderFleet(robots);
  } catch (err) {
    // Discovery being briefly unreachable should not disturb the page.
    if (fleetCard) fleetCard.hidden = true;
  }
};

const startFleetPolling = () => {
  fetchFleet();
  if (fleetPollTimer) clearInterval(fleetPollTimer);
  fleetPollTimer = setInterval(fetchFleet, fleetPollIntervalMs);
};

const renderDispatch = (fleet) => {
  if (!fleet) return;
  const lines = [];

  (fleet.plans || []).forEach((plan) => {
    lines.push(`# ${plan.robotId}  (${plan.schema})`);
    lines.push(`# mission: ${plan.subMission}`);
    // the site's share for this robot, e.g. the orchard's aisles and trees
    Object.entries(plan.siteData || {}).forEach(([key, value]) => {
      if (Array.isArray(value)) {
        if (!value.length) return;
        const shown = value.length > 12 ? `${value.slice(0, 12).join(", ")}, ... (${value.length})` : value.join(", ");
        lines.push(`# ${key}: ${shown}`);
      } else if (value !== null && value !== undefined && value !== "") {
        lines.push(`# ${key}: ${typeof value === "object" ? JSON.stringify(value) : value}`);
      }
    });
    lines.push(plan.xml.trim());
    lines.push("");
  });

  (fleet.dispatch || []).forEach((entry) => {
    const suffix = entry.error ? ` - ${entry.error}` : "";
    lines.push(`# ${entry.robot_id}: ${entry.outcome} (${entry.host}:${entry.port})${suffix}`);
  });

  Object.entries(fleet.failures || {}).forEach(([robotId, error]) => {
    lines.push(`# ${robotId}: no plan generated - ${error}`);
  });

  if (lines.length && resultOutput) {
    resultOutput.value = lines.join("\n");
  }
};

const summarizeDispatch = (fleet) => {
  const entries = (fleet && fleet.dispatch) || [];
  if (!entries.length) return null;
  const ok = entries.filter(
    (e) => e.outcome === "dispatched" || e.outcome === "unacknowledged"
  ).length;
  const failed = entries.length - ok;
  if (failed === 0) {
    return `Sent to ${ok} robot${ok === 1 ? "" : "s"}`;
  }
  return `Sent to ${ok} of ${entries.length}; ${failed} failed`;
};

const initLeafletMap = () => {
  if (!mapEl || !window.L) return;
  mapInstance = window.L.map(mapEl, {
    zoomControl: true,
    maxZoom: 20,
  }).setView([0, 0], 2);

  const streets = window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 20,
    attribution: "&copy; OpenStreetMap contributors",
  });

  const satellite = window.L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    {
      maxZoom: 20,
      attribution: "Tiles &copy; Esri",
    }
  );

  const labels = window.L.tileLayer(
    "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
    {
      maxZoom: 20,
      attribution: "Labels &copy; Esri",
    }
  );

  satellite.addTo(mapInstance);
  labels.addTo(mapInstance);

  const baseLayers = {
    Streets: streets,
    Satellite: satellite,
  };

  const overlays = {
    Labels: labels,
  };

  window.L.control.layers(baseLayers, overlays, { collapsed: true }).addTo(mapInstance);

  mapInstance.on("baselayerchange", (event) => {
    if (event && event.name) {
      activeBaseLayer = event.name;
    }
    scheduleFitToLastBounds();
  });
};

const startRecording = async () => {
  if (!canUseLiveRecording()) {
    setStatus("Live recording unavailable. Opening phone audio capture...");
    promptNativeAudioCapture();
    return;
  }

  if (!window.isSecureContext) {
    // Android Chrome blocks getUserMedia on non-HTTPS origins.
    setStatus("Mic requires HTTPS on mobile. Opening phone audio capture...");
    promptNativeAudioCapture();
    return;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    audioChunks = [];
    let totalBytes = 0;
    mediaRecorder = new MediaRecorder(stream);
    mediaRecorder.ondataavailable = (event) => {
      if (event.data.size > 0) {
        audioChunks.push(event.data);
        totalBytes += event.data.size;
      }
    };
    mediaRecorder.onstop = async () => {
      stream.getTracks().forEach((track) => track.stop());
      recording = false;
      setMicState("mic-loading");
      setStatus("Audio ready to upload");
      const durationMs = Date.now() - recordingStartedAt;
      await uploadAudio({ durationMs, recordedBytes: totalBytes });
    };
    mediaRecorder.start();
    recording = true;
    recordingStartedAt = Date.now();
    setMicState("mic-recording");
    setStatus("Recording audio...");
  } catch (err) {
    setStatus("Unable to access microphone. Opening phone audio capture...");
    promptNativeAudioCapture();
  }
};

const uploadAudio = async ({ durationMs, recordedBytes }) => {
  if (!audioChunks.length) {
    setStatus("No audio recorded");
    setMicState("mic-idle");
    return;
  }

  const minDurationMs = 800;
  const minBytes = 2048;
  if ((durationMs || 0) < minDurationMs || (recordedBytes || 0) < minBytes) {
    setStatus("No speech detected");
    setMicState("mic-idle");
    return;
  }

  const audioBlob = new Blob(audioChunks, { type: "audio/webm" });
  await sendRequest({ audioBlob, includeText: false });
  setMicState("mic-idle");
};

const sendRequest = async ({ audioBlob, audioFilename = "audio.webm", includeText = true } = {}) => {
  const mode = targetMode();
  const payload = {
    text: includeText && promptInput ? promptInput.value.trim() || null : null,
    schema: schemaSelect ? schemaSelect.value : null,
    targetMode: mode,
    lintXml: lintXmlCheckbox ? lintXmlCheckbox.checked : true,
    saveMission: saveMissionCheckbox ? saveMissionCheckbox.checked : true,
    tcpHost: tcpHostInput ? tcpHostInput.value.trim() || null : null,
    tcpPort: tcpPortInput ? tcpPortInput.value.trim() || null : null,
  };

  const selectedContext = getSelectedContext();
  if (selectedContext.length) {
    payload.contextFiles = selectedContext;
  }

  const selectedSiteOption = getSelectedSiteOption();
  if (selectedSiteOption) {
    payload.siteOption = selectedSiteOption;
  }

  // In fleet mode the schemas come from the robots that answered. Only the
  // manual path needs the operator to name one.
  const usingFleet = mode === "fleet" && fleetEnabled && fleetEligibleCount > 0;
  if (!usingFleet && !payload.schema) {
    setStatus(
      mode === "fleet"
        ? "No robots are ready. Switch to manual, or start a robot."
        : "Please select a schema"
    );
    setMicState("mic-idle");
    return;
  }

  const formData = new FormData();
  formData.append("request", JSON.stringify(payload));
  if (audioBlob) {
    formData.append("file", audioBlob, audioFilename);
  }

  if (resultOutput) resultOutput.value = "";
  setToastVisible(false);
  if (sttOutput) sttOutput.value = "";
  setStatus("Generating...");
  try {
    const response = await fetchWithTimeout(
      "/generate",
      {
        method: "POST",
        body: formData,
      },
      30000
    );

    if (!response.ok || !response.body) {
      setStatus("Generation failed");
      setMicState("mic-idle");
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      lines.forEach((line) => {
        const trimmed = line.trim();
        if (!trimmed) return;
        try {
          const message = JSON.parse(trimmed);
          if (message.stt) {
            if (sttOutput) sttOutput.value = message.stt;
            if (!payload.text && promptInput) {
              promptInput.value = message.stt;
              autoGrowPrompt();
              updateMicButtonMode();
            }
          }
          if (message.error) {
            setStatus(message.error);
          }
          if (message.result) {
            if (resultOutput) resultOutput.value = message.result;
            if (debugEnabled) {
              setToastVisible(true);
            }
          }
          if (message.mission) {
            saveMissionToStorage(message.mission);
            populateSavedMissions();
            selectSavedMissions([message.mission.id]);
          }
          if (message.mapPoints) {
            drawGpsHull(message.mapPoints);
          }
          if (message.visitPoints) {
            drawVisitPins(message.visitPoints);
          }
          if (message.fleet) {
            renderDispatch(message.fleet);
            const summary = summarizeDispatch(message.fleet);
            if (summary) setStatus(summary);
            // A robot may have flipped to busy on accepting this mission.
            fetchFleet();
          }
        } catch (err) {
          console.error("Bad NDJSON", err);
        }
      });
    }

    setStatus("Done");
  } catch (err) {
    if (err && err.name === "AbortError") {
      setStatus("Request timed out. Try again.");
    } else {
      setStatus("Generation failed");
    }
  } finally {
    setMicState("mic-idle");
  }
};

if (micBtn) {
  micBtn.addEventListener("click", async () => {
    if (recording) {
      if (mediaRecorder) {
        mediaRecorder.stop();
      }
      return;
    }
    if (hasPromptText()) {
      setMicState("mic-loading");
      await sendRequest();
      return;
    }
    await startRecording();
  });
}
if (audioCaptureInput) {
  audioCaptureInput.addEventListener("change", async (event) => {
    const input = event.target;
    const file = input && input.files && input.files[0] ? input.files[0] : null;
    if (!file) {
      setStatus("Audio capture canceled");
      return;
    }
    setMicState("mic-loading");
    setStatus("Uploading captured audio...");
    await sendRequest({
      audioBlob: file,
      audioFilename: file.name || "capture_audio",
      includeText: false,
    });
    input.value = "";
  });
}
if (settingsBtn) {
  settingsBtn.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    const opening = isHidden(settingsPanel);
    setPanelOpen(settingsPanel, settingsBtn, opening);
    if (opening) {
      fetchSchemas();
      fetchContextFiles();
      fetchSite();
      fetchTcpDefaults();
    }
  });
}
if (missionsBtn) {
  missionsBtn.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    togglePanel(missionsPanel, missionsBtn);
  });
}
if (settingsPanel) {
  settingsPanel.addEventListener("click", (event) => {
    event.stopPropagation();
  });
}
if (missionsPanel) {
  missionsPanel.addEventListener("click", (event) => {
    event.stopPropagation();
  });
}
document.addEventListener("click", (event) => {
  if (!isHidden(settingsPanel)) {
    if (
      (settingsWrapper && settingsWrapper.contains(event.target)) ||
      (settingsPanel && settingsPanel.contains(event.target)) ||
      (settingsBtn && settingsBtn.contains(event.target))
    ) {
      return;
    }
    setPanelOpen(settingsPanel, settingsBtn, false);
  }
  if (!isHidden(missionsPanel)) {
    if (
      (missionsWrapper && missionsWrapper.contains(event.target)) ||
      (missionsPanel && missionsPanel.contains(event.target)) ||
      (missionsBtn && missionsBtn.contains(event.target))
    ) {
      return;
    }
    setPanelOpen(missionsPanel, missionsBtn, false);
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    setPanelOpen(settingsPanel, settingsBtn, false);
    setPanelOpen(missionsPanel, missionsBtn, false);
  }
});

if (xmlToastClose) {
  xmlToastClose.addEventListener("click", () => {
    setToastVisible(false);
  });
}

if (promptInput) {
  promptInput.addEventListener("input", () => {
    autoGrowPrompt();
    updateMicButtonMode();
  });
  promptInput.addEventListener("keydown", async (event) => {
    if (event.key !== "Enter" || event.shiftKey) return;
    if (event.isComposing) return;
    event.preventDefault();
    if (!hasPromptText() || recording) return;
    setMicState("mic-loading");
    await sendRequest();
  });
  autoGrowPrompt();
  updateMicButtonMode();
}
if (debugModeCheckbox) {
  setDebugVisibility(debugModeCheckbox.checked);
  debugModeCheckbox.addEventListener("change", (event) => {
    setDebugVisibility(event.target.checked);
  });
} else {
  setDebugVisibility(false);
}
if (loadSavedMissionBtn) {
  loadSavedMissionBtn.addEventListener("click", () => {
    loadSavedMission();
  });
}
if (sendSavedMissionBtn) {
  sendSavedMissionBtn.addEventListener("click", () => {
    sendSavedMission();
  });
}
if (clearSavedMissionBtn) {
  clearSavedMissionBtn.addEventListener("click", () => {
    clearSavedMission();
  });
}
if (clearAllMissionsBtn) {
  clearAllMissionsBtn.addEventListener("click", () => {
    clearAllMissions();
  });
}
if (targetModeSelect) {
  targetModeSelect.addEventListener("change", applyTargetMode);
}
applyTargetMode();
fetchSchemas();
fetchContextFiles();
fetchSite();
fetchTcpDefaults();
startFleetPolling();
window.addEventListener("resize", scheduleFitToLastBounds);
hydrateSavedMissionsFromServer();
populateSavedMissions();
setStatus("Ready");
