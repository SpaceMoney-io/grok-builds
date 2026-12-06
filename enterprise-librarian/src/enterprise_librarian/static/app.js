const state = { role: null, token: "", sel: "" };

const gate = document.querySelector("#gate");
const app = document.querySelector("#app");
const who = document.querySelector("#who");
const transcript = document.querySelector("#transcript");
const evidence = document.querySelector("#evidence");
const question = document.querySelector("#question");

function headers(json) {
  const h = {};
  if (json) h["Content-Type"] = "application/json";
  if (state.role === "admin") h.Authorization = `Bearer ${state.token}`;
  if (state.role === "technician") h["X-Member-Id"] = "tech-demo";
  return h;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = data.error && data.error.message ? data.error.message : response.statusText;
    throw new Error(message);
  }
  return data;
}

function enter(role) {
  state.role = role;
  gate.hidden = true;
  app.hidden = false;
  who.textContent = role === "admin" ? "Admin" : "Technician tech-demo";
  document.querySelector("#admin-tab").hidden = role !== "admin";
  if (role === "admin") document.querySelector("#admin-tab").click();
}

document.querySelector("#enter-tech").onclick = () => enter("technician");
document.querySelector("#admin-form").onsubmit = (event) => {
  event.preventDefault();
  state.token = document.querySelector("#admin-token").value || "demo-admin";
  enter("admin");
};

document.querySelectorAll(".tabs button").forEach((button) => {
  button.onclick = () => {
    document.querySelectorAll(".tabs button").forEach((item) => item.classList.remove("on"));
    button.classList.add("on");
    const tab = button.dataset.tab;
    document.querySelector("#chat").hidden = tab !== "chat";
    document.querySelector("#admin").hidden = tab !== "admin";
    if (tab === "admin") loadAdmin();
  };
});

document.querySelectorAll("[data-q]").forEach((button) => {
  button.onclick = () => {
    question.value = button.dataset.q;
    document.querySelector("#ask-form").requestSubmit();
  };
});

document.querySelector("#load-sel").onclick = async () => {
  const sample = await api("/api/samples/sel-dimm", { headers: headers() });
  state.sel = sample.text;
  question.value = sample.text;
  document.querySelector("#ask-form").requestSubmit();
};

document.querySelector("#ask-form").onsubmit = async (event) => {
  event.preventDefault();
  const text = question.value.trim();
  if (!text) return;
  transcript.insertAdjacentHTML("beforeend", `<div class="bubble ask"></div>`);
  transcript.lastChild.textContent = text;
  try {
    const looksLikeLog = /\|/.test(text) && /^\s*\d+\s*\|/m.test(text) || text.includes("Uncorrectable ECC") || text.includes("@odata") || text.includes("Reallocated_Sector");
    const path = looksLikeLog ? "/api/logs" : "/api/ask";
    const body = looksLikeLog ? { text } : { question: text };
    const result = await api(path, { method: "POST", headers: headers(true), body: JSON.stringify(body) });
    renderAnswer(result);
  } catch (error) {
    transcript.insertAdjacentHTML("beforeend", `<div class="bubble"></div>`);
    transcript.lastChild.textContent = error.message;
  }
};

function renderAnswer(result) {
  const node = document.createElement("div");
  node.className = "bubble";
  const sharing = document.createElement("p");
  sharing.className = "muted";
  sharing.textContent = `Sharing ${result.sharing || "PROJECT"}${result.refused ? " · not in the documents" : ""}`;
  node.appendChild(sharing);
  (result.safety_warnings || []).forEach((warning) => {
    const banner = document.createElement("div");
    banner.className = "safety";
    banner.textContent = `${warning.category}: ${warning.text} (${warning.title} rev ${warning.revision}, page ${warning.page})`;
    node.appendChild(banner);
  });
  const answer = document.createElement("div");
  answer.textContent = result.answer || "";
  node.appendChild(answer);
  if (result.model_notes) {
    const notes = document.createElement("p");
    notes.className = "muted";
    notes.textContent = `Grok commentary (check it against the cited page): ${result.model_notes}`;
    node.appendChild(notes);
  }
  transcript.appendChild(node);
  evidence.innerHTML = "<h2>Cited pages</h2>";
  (result.citations || []).forEach((cite) => {
    const block = document.createElement("article");
    const title = document.createElement("h3");
    title.textContent = `${cite.title} · rev ${cite.revision} · page ${cite.page}`;
    const excerpt = document.createElement("p");
    excerpt.textContent = cite.excerpt || "";
    block.appendChild(title);
    block.appendChild(excerpt);
    evidence.appendChild(block);
  });
  (result.images || []).forEach((image) => {
    const img = document.createElement("img");
    img.alt = `Cited page ${image.page}`;
    img.src = `data:${image.media_type};base64,${image.png_base64}`;
    evidence.appendChild(img);
  });
}

async function loadAdmin() {
  const data = await api("/api/documents", { headers: headers() });
  const rows = document.querySelector("#doc-rows");
  rows.innerHTML = "";
  data.documents.forEach((doc) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td></td><td></td><td></td><td></td><td></td><td></td>`;
    const cells = tr.querySelectorAll("td");
    cells[0].textContent = doc.title;
    cells[1].textContent = doc.revision;
    cells[2].textContent = doc.status;
    cells[3].textContent = String(doc.page_count);
    cells[4].textContent = String(doc.low_confidence_count);
    cells[5].textContent = doc.confidentiality;
    rows.appendChild(tr);
  });
  const review = await api("/api/review", { headers: headers() });
  const host = document.querySelector("#review");
  host.innerHTML = "";
  if (!review.components.length && !review.pages.length) {
    host.textContent = "Nothing is waiting for verification.";
  }
  review.components.forEach((item) => {
    const form = document.createElement("form");
    form.className = "review-item";
    form.innerHTML = `<p></p><label>Ref des <input name="refdes" /></label><button type="submit">Mark verified</button>`;
    form.querySelector("p").textContent = `${item.refdes} ${item.value} in ${item.block_name} · confidence ${item.confidence} · page ${item.page}`;
    form.refdes.value = item.refdes.replace("?", "");
    form.onsubmit = async (event) => {
      event.preventDefault();
      await api(`/api/components/${item.id}/verify`, {
        method: "POST",
        headers: headers(true),
        body: JSON.stringify({ refdes: form.refdes.value }),
      });
      loadAdmin();
    };
    host.appendChild(form);
  });
  review.pages.forEach((page) => {
    const p = document.createElement("p");
    p.textContent = `Page ${page.page} (${page.kind}): ${page.reason}`;
    host.appendChild(p);
  });
}

document.querySelector("#upload-form").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target;
  const body = new FormData(form);
  const response = await fetch("/api/documents", { method: "POST", headers: headers(false), body });
  const data = await response.json();
  if (!response.ok) {
    alert(data.error.message);
    return;
  }
  form.reset();
  loadAdmin();
};
