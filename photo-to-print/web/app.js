import * as THREE from "three";
import { STLLoader } from "/assets/vendor/three/STLLoader.js";

const statusEl = document.querySelector("#status");
const formError = document.querySelector("#form-error");
const filesInput = document.querySelector("#files");
const drop = document.querySelector("#drop");
const dropLabel = document.querySelector("#drop-label");
const analyzeButton = document.querySelector("#analyze");
const buildButton = document.querySelector("#build");
const review = document.querySelector("#review");
const result = document.querySelector("#result");
const samplesEl = document.querySelector("#samples");

let jobId = null;
let chosenFiles = [];
let viewer = null;

function showError(message) {
  formError.hidden = !message;
  formError.textContent = message || "";
}

async function readJson(response) {
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = payload.error || payload.detail || response.statusText;
    throw new Error(typeof detail === "string" ? detail : "Request failed");
  }
  return payload;
}

let busyCount = 0;

function setBusy(button, busy, label) {
  button.disabled = busy;
  if (label) button.textContent = label;
  busyCount += busy ? 1 : -1;
  if (busyCount < 0) busyCount = 0;
  document.documentElement.classList.toggle("is-working", busyCount > 0);
}

function themeHex(name, fallback) {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const hex = /^#[0-9a-fA-F]{6}/.test(raw) ? raw.slice(0, 7) : fallback;
  return Number.parseInt(hex.slice(1), 16);
}

filesInput.addEventListener("change", () => {
  chosenFiles = [...filesInput.files];
  dropLabel.textContent = chosenFiles.length
    ? chosenFiles.map((file) => file.name).join(", ")
    : "Drop photos here, or choose files";
});

["dragover", "dragenter"].forEach((name) => {
  drop.addEventListener(name, (event) => {
    event.preventDefault();
    drop.classList.add("over");
  });
});
["dragleave", "drop"].forEach((name) => {
  drop.addEventListener(name, (event) => {
    event.preventDefault();
    drop.classList.remove("over");
  });
});
drop.addEventListener("drop", (event) => {
  chosenFiles = [...event.dataTransfer.files];
  dropLabel.textContent = chosenFiles.map((file) => file.name).join(", ");
});

function renderSpec(spec) {
  review.hidden = false;
  result.hidden = true;
  document.querySelector("#summary").textContent = spec.summary || spec.name;
  document.querySelector("#category").value = spec.category;
  const reference = document.querySelector("#reference");
  if (spec.reference && spec.reference.present && spec.mm_per_pixel) {
    reference.hidden = false;
    reference.textContent =
      `Scale came from a ${spec.reference.kind.replaceAll("_", " ")} ` +
      `(${spec.mm_per_pixel.toFixed(3)} mm per pixel). Confirm the size you will print.`;
  } else if (spec.reference && spec.reference.present) {
    reference.hidden = false;
    reference.textContent = spec.reference.notes || "A reference was reported, but it did not produce a scale.";
  } else {
    reference.hidden = false;
    reference.textContent = "No reference object was found. Treat every dimension as approximate until you measure one.";
  }
  const warnings = document.querySelector("#spec-warnings");
  warnings.replaceChildren(
    ...(spec.warnings || []).map((text) => {
      const item = document.createElement("li");
      item.textContent = text;
      return item;
    })
  );
  const table = document.createElement("table");
  const head = document.createElement("tr");
  ["Dimension", "Millimeters", "How it was set"].forEach((label) => {
    const cell = document.createElement("th");
    cell.textContent = label;
    head.append(cell);
  });
  table.append(head);
  for (const dimension of spec.dimensions) {
    const row = document.createElement("tr");
    const name = document.createElement("td");
    name.textContent = dimension.description || dimension.name;
    const value = document.createElement("td");
    const input = document.createElement("input");
    input.type = "number";
    input.min = "0.1";
    input.max = "2000";
    input.step = "0.1";
    input.value = String(dimension.value_mm);
    input.dataset.name = dimension.name;
    value.append(input);
    const meta = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `conf ${dimension.source}`;
    badge.textContent = `${dimension.source} · ${Math.round(dimension.confidence * 100)}%`;
    meta.append(badge);
    row.append(name, value, meta);
    table.append(row);
  }
  const host = document.querySelector("#dimensions");
  host.replaceChildren(table);
}

function collectDimensions() {
  const dimensions = {};
  document.querySelectorAll("#dimensions input").forEach((input) => {
    dimensions[input.dataset.name] = Number(input.value);
  });
  return dimensions;
}

function renderResult(payload) {
  result.hidden = false;
  const report = payload.report;
  const bbox = report.bbox_mm.map((value) => value.toFixed(1)).join(" × ");
  document.querySelector("#metrics").textContent =
    `${bbox} mm · ${report.volume_mm3.toFixed(0)} mm³ · ` +
    `${report.pla_grams.toFixed(1)} g solid PLA · ` +
    (report.fits_bed ? "fits the bed" : "larger than the bed");
  const warnings = document.querySelector("#report-warnings");
  warnings.replaceChildren(...(report.warnings || []).map((text) => {
    const item = document.createElement("li");
    item.textContent = text;
    return item;
  }));
  const notes = document.querySelector("#report-notes");
  notes.replaceChildren(...(report.notes || []).map((text) => {
    const item = document.createElement("li");
    item.textContent = text;
    return item;
  }));
  const downloads = document.querySelector("#downloads");
  downloads.replaceChildren();
  const labels = {
    "model.stl": "STL",
    "model.3mf": "3MF",
    "model.step": "STEP",
    "model.py": "CadQuery source",
    "model.scad": "OpenSCAD source",
    "print_report.json": "Print report",
  };
  for (const [name, href] of Object.entries(payload.files || {})) {
    if (name === "views" || !labels[name]) continue;
    const link = document.createElement("a");
    link.className = "button";
    link.href = href;
    link.textContent = labels[name];
    downloads.append(link);
  }
  const gallery = document.querySelector("#gallery");
  gallery.replaceChildren();
  const views = (payload.files && payload.files.views) || {};
  for (const [name, href] of Object.entries(views)) {
    const figure = document.createElement("figure");
    const image = document.createElement("img");
    image.src = href;
    image.alt = `${name} view`;
    const caption = document.createElement("figcaption");
    caption.textContent = name.replaceAll("_", " ");
    figure.append(image, caption);
    gallery.append(figure);
  }
  if (payload.files && payload.files["model.stl"]) {
    showMesh(payload.files["model.stl"]);
  }
}

function showMesh(url) {
  const host = document.querySelector("#viewport");
  if (!viewer) viewer = makeViewer(host);
  const loader = new STLLoader();
  loader.load(url, (geometry) => {
    geometry.computeVertexNormals();
    geometry.computeBoundingBox();
    const center = geometry.boundingBox.getCenter(new THREE.Vector3());
    geometry.translate(-center.x, -center.y, -center.z);
    const size = geometry.boundingBox.getSize(new THREE.Vector3());
    viewer.mesh.geometry.dispose();
    viewer.mesh.geometry = geometry;
    if (viewer.edges) {
      viewer.mesh.remove(viewer.edges);
      viewer.edges.geometry.dispose();
    }
    const edges = new THREE.LineSegments(
      new THREE.EdgesGeometry(geometry, 40),
      viewer.edgeMaterial
    );
    viewer.mesh.add(edges);
    viewer.edges = edges;
    // Print files are Z-up. Three.js is Y-up, so stand the preview on the bed.
    viewer.mesh.rotation.x = -Math.PI / 2;
    viewer.grid.position.y = -size.z / 2;
    viewer.distance = Math.max(size.length() * 1.6, 1);
    viewer.render();
  });
}

function makeViewer(host) {
  const space = themeHex("--viewport-bg", "#05070b");
  const metal = themeHex("--metal", "#d5dbe3");
  const accent = themeHex("--accent", "#cfff7f");
  const gridLine = themeHex("--grid", "#8b949e");
  const gridMajor = themeHex("--grid-strong", "#c5ccd4");
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(space, 1);
  host.replaceChildren(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, 1, 0.1, 5000);
  scene.add(new THREE.AmbientLight(0xe7edf3, 0.72));
  const key = new THREE.DirectionalLight(0xffffff, 1.7);
  key.position.set(1.6, 2.8, 2.0);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0xc5ced8, 0.55);
  fill.position.set(-1.8, 1.0, 1.6);
  scene.add(fill);
  const rim = new THREE.DirectionalLight(accent, 0.35);
  rim.position.set(-2.4, 1.5, -2.6);
  scene.add(rim);
  const mesh = new THREE.Mesh(
    new THREE.BoxGeometry(1, 1, 1),
    new THREE.MeshPhongMaterial({ color: metal, specular: 0xffffff, shininess: 72 })
  );
  scene.add(mesh);
  const edgeMaterial = new THREE.LineBasicMaterial({ color: accent, transparent: true, opacity: 0.9 });
  const grid = new THREE.GridHelper(200, 10, gridMajor, gridLine);
  scene.add(grid);
  const state = {
    renderer, scene, camera, mesh, grid, edgeMaterial, edges: null,
    distance: 80, yaw: 0.6, pitch: 0.4, dragging: false,
  };
  function resize() {
    const width = host.clientWidth || 640;
    const height = host.clientHeight || 420;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }
  function render() {
    resize();
    const { distance, yaw, pitch } = state;
    camera.position.set(
      distance * Math.cos(pitch) * Math.sin(yaw),
      distance * Math.sin(pitch),
      distance * Math.cos(pitch) * Math.cos(yaw)
    );
    camera.lookAt(0, 0, 0);
    renderer.render(scene, camera);
  }
  state.render = render;
  host.addEventListener("pointerdown", (event) => {
    state.dragging = true;
    state.lastX = event.clientX;
    state.lastY = event.clientY;
    host.setPointerCapture(event.pointerId);
  });
  host.addEventListener("pointerup", () => {
    state.dragging = false;
  });
  host.addEventListener("pointermove", (event) => {
    if (!state.dragging) return;
    state.yaw += (event.clientX - state.lastX) * 0.01;
    state.pitch = Math.max(-1.2, Math.min(1.2, state.pitch + (event.clientY - state.lastY) * 0.01));
    state.lastX = event.clientX;
    state.lastY = event.clientY;
    render();
  });
  host.addEventListener("wheel", (event) => {
    event.preventDefault();
    state.distance = Math.max(5, state.distance * (event.deltaY > 0 ? 1.08 : 0.92));
    render();
  }, { passive: false });
  window.addEventListener("resize", render);
  render();
  return state;
}

analyzeButton.addEventListener("click", async () => {
  showError("");
  if (!chosenFiles.length) {
    showError("Choose at least one photo, or run a bundled sample.");
    return;
  }
  const body = new FormData();
  chosenFiles.forEach((file) => body.append("images", file));
  body.append("mode", document.querySelector("#mode").value);
  body.append("notes", document.querySelector("#notes").value);
  setBusy(analyzeButton, true, "Reading…");
  try {
    const payload = await readJson(await fetch("/api/analyze", { method: "POST", body }));
    jobId = payload.job_id;
    renderSpec(payload.spec);
    statusEl.textContent = payload.demo
      ? "Offline sample. No call was made."
      : "Spec is ready. Confirm the dimensions, then build.";
  } catch (error) {
    showError(error.message);
  } finally {
    setBusy(analyzeButton, false, "Read the photo");
  }
});

buildButton.addEventListener("click", async () => {
  showError("");
  if (!jobId) return;
  setBusy(buildButton, true, "Building…");
  statusEl.textContent = "Building the solid…";
  try {
    const payload = await readJson(await fetch(`/api/jobs/${jobId}/build`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        category: document.querySelector("#category").value,
        dimensions: collectDimensions(),
        accept_estimates: true,
      }),
    }));
    renderResult(payload);
    statusEl.textContent = "Files are ready.";
  } catch (error) {
    showError(error.message);
    statusEl.textContent = "Build did not finish.";
  } finally {
    setBusy(buildButton, false, "Build the printable files");
  }
});

async function boot() {
  try {
    const health = await readJson(await fetch("/api/health"));
    statusEl.textContent = health.api_key_configured
      ? `Live models: ${health.vision_model} and ${health.image_model}.`
      : "No XAI_API_KEY. Bundled samples still build. A real photo needs a key in .env.";
    const listed = await readJson(await fetch("/api/samples"));
    for (const sample of listed.samples) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary";
      button.textContent = sample.title;
      button.title = sample.blurb;
      button.addEventListener("click", async () => {
        showError("");
        setBusy(button, true);
        try {
          const payload = await readJson(await fetch(`/api/samples/${sample.name}/analyze`, { method: "POST" }));
          jobId = payload.job_id;
          renderSpec(payload.spec);
          statusEl.textContent = "Offline sample. Vision output is the bundled fixture, not a live Grok call.";
        } catch (error) {
          showError(error.message);
        } finally {
          setBusy(button, false);
        }
      });
      samplesEl.append(button);
    }
  } catch (error) {
    statusEl.textContent = "The page could not reach the server.";
    showError(error.message);
  }
}

boot();
