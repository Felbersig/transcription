const $ = (s) => document.querySelector(s);
const LABELS = {
  queued: "En attente",
  downloading: "Téléchargement",
  converting: "Préparation de l'audio",
  transcribing: "Transcription",
  done: "Terminé",
  error: "Erreur",
};
const FINI = ["done", "error"];
let nav = 0;
let timer = null;
let cur = null;
let fichier = null;

async function api(url, opts) {
  const r = await fetch(url, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw data.error || "Erreur du serveur";
  return data;
}

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

function hms(t) {
  t = Math.floor(t);
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  return (h ? h + ":" : "") + String(m).padStart(h ? 2 : 1, "0") + ":" + String(s).padStart(2, "0");
}

function duree(t) {
  const h = Math.floor(t / 3600), m = Math.round((t % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, "0")}` : `${m} min`;
}

function label(m) {
  let s = m.paused && !FINI.includes(m.status) ? "En pause" : LABELS[m.status];
  if (!FINI.includes(m.status) && m.status !== "queued") s += ` ${Math.floor(m.progress * 100)} %`;
  if (m.status === "done" && m.duration) s += ` · ${duree(m.duration)}`;
  if (m.status === "error") s += ` : ${m.error}`;
  return s;
}

function route() {
  nav++;
  clearTimeout(timer);
  const h = location.hash.slice(1) || "nouvelle";
  const tab = h.startsWith("t/") ? "liste" : h;
  document.querySelectorAll("main > section").forEach((s) => (s.hidden = true));
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("actif", a.dataset.tab === tab));
  const a = $("#lecteur");
  a.pause();
  if (cur && cur.edit) {
    sauver();
    modeEdition(false);
  }
  if (h.startsWith("t/")) openView(h.slice(2));
  else if (h === "liste") showList();
  else $("#nouvelle").hidden = false;
}

// Nouvelle transcription
function choisir(f) {
  fichier = f || null;
  $("#zone-texte").textContent = fichier ? fichier.name : "Glisser un fichier audio ou vidéo ici, ou cliquer pour choisir";
  $("#zone").classList.toggle("choisi", !!fichier);
  if (fichier) $("#lien").value = "";
}

$("#fichier").onchange = (e) => choisir(e.target.files[0]);
$("#lien").oninput = () => fichier && $("#lien").value && choisir(null);
const zone = $("#zone");
zone.ondragover = (e) => { e.preventDefault(); zone.classList.add("survol"); };
zone.ondragleave = () => zone.classList.remove("survol");
zone.ondrop = (e) => {
  e.preventDefault();
  zone.classList.remove("survol");
  choisir(e.dataTransfer.files[0]);
};

function envoyer(f) {
  return new Promise((ok, ko) => {
    const x = new XMLHttpRequest();
    x.open("POST", "/api/upload");
    x.setRequestHeader("X-Filename", encodeURIComponent(f.name));
    x.upload.onprogress = (e) => ($("#envoi-barre").value = e.loaded / e.total);
    x.onload = () => (x.status === 200 ? ok(JSON.parse(x.responseText)) : ko("L'envoi du fichier a échoué."));
    x.onerror = () => ko("L'envoi du fichier a échoué.");
    x.send(f);
  });
}

$("#go").onclick = async () => {
  const lien = $("#lien").value.trim();
  $("#msg").textContent = "";
  if (!fichier && !lien) return ($("#msg").textContent = "Colle un lien ou choisis un fichier.");
  $("#go").disabled = true;
  $("#envoi").hidden = !fichier;
  try {
    const job = fichier
      ? await envoyer(fichier)
      : await api("/api/link", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: lien }) });
    $("#lien").value = "";
    choisir(null);
    location.hash = "t/" + job.id;
  } catch (e) {
    $("#msg").textContent = e;
  } finally {
    $("#go").disabled = false;
    $("#envoi").hidden = true;
  }
};

// Mes transcriptions
async function showList() {
  const tok = nav;
  $("#liste").hidden = false;
  const items = await api("/api/list").catch(() => null);
  if (tok !== nav || !items) return;
  $("#vide").hidden = items.length > 0;
  $("#items").innerHTML = items.map((m) => {
    const date = new Date(m.created * 1000).toLocaleString("fr-FR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    const cls = FINI.includes(m.status) ? m.status : "en-cours";
    return `<li><a href="#t/${m.id}"><span><span class="nom">${esc(m.title)}</span><br><span class="date">${date}</span></span><span class="etat ${cls}">${esc(label(m))}</span></a></li>`;
  }).join("");
  if (items.some((m) => !FINI.includes(m.status))) timer = setTimeout(showList, 2000);
}

// Vue d'une transcription
function openView(id) {
  cur = { id, n: 0, starts: [], els: [], para: null, meta: null, on: null, edit: false };
  $("#vue").hidden = false;
  $("#titre").textContent = "";
  $("#infos").textContent = "";
  $("#texte").innerHTML = "";
  $("#formats").hidden = true;
  document.querySelectorAll("#formats a[data-fmt]").forEach((a) => (a.href = `/api/t/${id}/download/${a.dataset.fmt}`));
  const a = $("#lecteur");
  a.removeAttribute("src");
  a.load();
  scrollTo(0, 0);
  refresh();
}

async function refresh() {
  const tok = nav, c = cur;
  let d;
  try {
    d = await api(`/api/t/${c.id}?since=${c.n}`);
  } catch {
    if (tok === nav) location.hash = "liste";
    return;
  }
  if (tok !== nav) return;
  const enBas = innerHeight + scrollY >= document.body.scrollHeight - 150;
  if (c.n === 0 && d.meta.edited) {
    await chargerEdition();
    c.n = d.words.length;
  } else {
    ajouterMots(d.words);
  }
  afficherMeta(d.meta);
  if (d.meta.status === "done") analyser();
  if (!FINI.includes(d.meta.status)) {
    if (enBas && d.words.length && c.n > d.words.length) scrollTo(0, document.body.scrollHeight);
    timer = setTimeout(refresh, 1500);
  }
}

function ajouterMots(ws) {
  const texte = $("#texte");
  for (const [s, e, w, br, p] of ws) {
    if (br || !cur.para) {
      cur.para = document.createElement("p");
      const h = document.createElement("span");
      h.className = "h";
      h.contentEditable = "false";
      h.dataset.s = s;
      h.textContent = hms(s);
      cur.para.append(h);
      texte.append(cur.para);
    } else if (/^\s/.test(w)) {
      cur.para.append(" ");
    }
    const sp = document.createElement("span");
    sp.dataset.s = s;
    sp.dataset.e = e;
    sp.dataset.p = p ?? 1;
    sp.textContent = w.trim();
    cur.para.append(sp);
    cur.starts.push(s);
    cur.els.push(sp);
  }
  cur.n += ws.length;
}

function afficherMeta(m) {
  cur.meta = m;
  const fini = FINI.includes(m.status);
  $("#titre").textContent = m.title;
  $("#infos").textContent = [label(m), m.device && `sur ${m.device}`, !m.audio && m.audio_error && "audio illisible pour l'écoute"]
    .filter(Boolean).join(" · ");
  $("#barre").hidden = fini;
  $("#barre").value = m.progress;
  $("#dl").disabled = cur.n === 0;
  const mo = m.audio_size ? ` (${Math.round(m.audio_size / 1048576)} Mo)` : "";
  $("#suppr-audio").textContent = "Supprimer l'audio" + mo;
  $("#suppr-audio").hidden = !m.audio || !fini;
  $("#suppr").hidden = !fini;
  $("#pause").hidden = $("#annuler").hidden = fini;
  $("#pause").textContent = m.paused ? "Reprendre" : "Pause";
  $("#astuce").hidden = !m.audio || cur.n === 0 || cur.edit;
  $("#edit").hidden = m.status !== "done" || cur.edit;
  $("#analyse").hidden = m.status !== "done";
  $("#analyse").classList.toggle("actif", analyseActive());
  $("#legende").hidden = m.status !== "done" || !analyseActive();
  $("#texte").classList.toggle("cliquable", m.audio && !cur.edit);
  const a = $("#lecteur");
  a.hidden = !m.audio;
  if (m.audio && !a.getAttribute("src")) a.src = `/api/t/${m.id}/audio`;
}

// Lecture 2 mots avant le mot cliqué (au plus 5 s avant, pour ne pas repartir d'un long silence)
$("#texte").onclick = (e) => {
  const el = e.target.closest("span[data-s]");
  if (!el || !cur.meta.audio || (cur.edit && !cur.ecoute)) return;
  const s = Number(el.dataset.s);
  const i = cur.els.indexOf(el);
  const a = $("#lecteur");
  a.currentTime = i >= 0 ? Math.max(cur.starts[Math.max(0, i - 2)], s - 5, 0) : s;
  cur.fin = null;
  if (cur.edit) {
    const apres = cur.els[Math.min(cur.els.length - 1, i + 2)] || el;
    cur.fin = Math.min(Number(apres.dataset.e || apres.dataset.s), Number(el.dataset.e || s) + 5);
    clearInterval(cur.surveille);
    cur.surveille = setInterval(arretPassage, 25);
  }
  a.play();
};

// Mode édition : arrête la lecture 2 mots après le mot cliqué
function arretPassage() {
  const a = $("#lecteur");
  if (cur.fin && !a.paused && a.currentTime < cur.fin) return;
  if (cur.fin && !a.paused) a.pause();
  cur.fin = null;
  clearInterval(cur.surveille);
}

$("#ecoute").onclick = () => {
  cur.ecoute = !cur.ecoute;
  $("#ecoute").classList.toggle("actif", cur.ecoute);
};

function indexMots() {
  cur.els = [...$("#texte").querySelectorAll("span[data-s]:not(.h)")];
  cur.starts = cur.els.map((el) => Number(el.dataset.s));
}

// Édition
const BALISES = new Set(["P", "DIV", "SPAN", "B", "STRONG", "U", "I", "EM", "BR", "FONT"]);
const ATTRIBUTS = ["data-s", "data-e", "data-p", "class", "style", "contenteditable"];

function nettoyer(root) {
  for (const el of [...root.querySelectorAll("*")]) {
    if (!BALISES.has(el.tagName)) {
      el.replaceWith(...el.childNodes);
      continue;
    }
    for (const at of [...el.attributes]) if (!ATTRIBUTS.includes(at.name)) el.removeAttribute(at.name);
  }
}

async function chargerEdition() {
  const d = await api(`/api/t/${cur.id}/edit`);
  const t = $("#texte");
  t.innerHTML = d.html;
  nettoyer(t);
  t.querySelectorAll(".h").forEach((h) => (h.contentEditable = "false"));
  indexMots();
}

// Reconstruit la liste des mots horodatés à partir du texte modifié (pour les exports)
function motsDepuis(root) {
  const out = [];
  let t = 0;
  for (const bloc of root.children) {
    const debut = out.length;
    let attente = "", el = null;
    const walker = document.createTreeWalker(bloc, NodeFilter.SHOW_TEXT);
    for (let n; (n = walker.nextNode()); ) {
      if (n.parentElement.closest(".h")) continue;
      const sp = n.parentElement.closest("span[data-s]");
      if (sp && sp === el) {
        out[out.length - 1][2] += n.data;
      } else if (sp) {
        el = sp;
        t = Number(sp.dataset.s);
        out.push([t, Number(sp.dataset.e || t), attente + n.data, 0, Number(sp.dataset.p || 1)]);
        attente = "";
      } else {
        attente += n.data;
        el = null;
      }
    }
    if (attente.trim()) out.push([t, t, attente, 0, 1]);
    if (out.length > debut) out[debut][3] = 1;
  }
  return out;
}

async function sauver() {
  clearTimeout(cur.minuteur);
  const id = cur.id, t = $("#texte");
  const copie = t.cloneNode(true);
  copie.querySelectorAll(".on, .pn, .doute").forEach((el) => el.classList.remove("on", "pn", "doute"));
  const corps = JSON.stringify({ html: copie.innerHTML, words: motsDepuis(t) });
  $("#sauve").textContent = "Enregistrement…";
  try {
    await api(`/api/t/${id}/edit`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: corps });
    if (cur.id === id) {
      cur.meta.edited = true;
      cur.modifie = false;
      $("#sauve").textContent = "Enregistré";
    }
  } catch {
    $("#sauve").textContent = "Échec de l'enregistrement";
  }
}

function planifier() {
  cur.modifie = true;
  $("#sauve").textContent = "Modifié";
  clearTimeout(cur.minuteur);
  cur.minuteur = setTimeout(sauver, 1500);
}

function modeEdition(on) {
  cur.edit = on;
  cur.ecoute = false;
  cur.fin = null;
  clearInterval(cur.surveille);
  $("#ecoute").classList.remove("actif");
  $("#ecoute").hidden = !(cur.meta && cur.meta.audio);
  const t = $("#texte");
  t.contentEditable = on ? "true" : "false";
  t.classList.toggle("edition", on);
  $("#outils").hidden = !on;
  $("#sauve").textContent = "";
  if (cur.meta) afficherMeta(cur.meta);
  if (on) {
    document.execCommand("defaultParagraphSeparator", false, "p");
    t.focus();
  } else {
    indexMots();
    analyser();
  }
}

$("#edit").onclick = () => modeEdition(true);
$("#fini").onclick = async () => {
  await sauver();
  modeEdition(false);
};
$("#original").onclick = async () => {
  if (!confirm("Annuler toutes les modifications et revenir au texte d'origine ?")) return;
  clearTimeout(cur.minuteur);
  await api(`/api/t/${cur.id}/edit`, { method: "DELETE" }).catch(() => {});
  modeEdition(false);
  openView(cur.id);
};
$("#outils").onmousedown = (e) => e.target.closest("[data-cmd]") && e.preventDefault();
$("#outils").onclick = (e) => {
  const b = e.target.closest("[data-cmd]");
  if (!b) return;
  if (b.dataset.cmd === "hilite") {
    document.execCommand("styleWithCSS", false, true);
    document.execCommand("hiliteColor", false, "#ffe58a");
    document.execCommand("styleWithCSS", false, false);
  } else {
    document.execCommand(b.dataset.cmd);
  }
  planifier();
};
$("#texte").oninput = () => {
  if (!cur.edit) return;
  const n = getSelection().anchorNode;
  const sp = n && (n.nodeType === 1 ? n : n.parentElement).closest("span[data-s]");
  if (sp) {
    sp.dataset.p = 1;
    sp.classList.remove("doute");
  }
  planifier();
};
$("#texte").onpaste = (e) => {
  if (!cur.edit) return;
  e.preventDefault();
  document.execCommand("insertText", false, e.clipboardData.getData("text/plain"));
};
window.addEventListener("beforeunload", (e) => {
  if (cur && cur.modifie) e.preventDefault();
});

// Remplace une expression partout, même si elle s'étend sur plusieurs mots (mots entiers, sans tenir compte des majuscules)
function remplacer(cherche, par) {
  const motif = cherche.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+");
  const re = new RegExp(`(?<![\\p{L}\\p{N}])${motif}(?![\\p{L}\\p{N}])`, "giu");
  let total = 0;
  for (const bloc of $("#texte").children) {
    const noeuds = [];
    let texte = "";
    const walker = document.createTreeWalker(bloc, NodeFilter.SHOW_TEXT);
    for (let n; (n = walker.nextNode()); ) {
      if (n.parentElement.closest(".h")) continue;
      noeuds.push({ n, debut: texte.length, long: n.data.length });
      texte += n.data;
    }
    for (const m of [...texte.matchAll(re)].reverse()) {
      const a = m.index, b = a + m[0].length;
      let premier = true;
      for (const { n, debut, long } of noeuds) {
        const lo = Math.max(a, debut), hi = Math.min(b, debut + long);
        if (lo >= hi) continue;
        n.data = n.data.slice(0, lo - debut) + (premier ? par : "") + n.data.slice(hi - debut);
        if (premier) {
          const sp = n.parentElement.closest("span[data-s]");
          if (sp) sp.dataset.p = 1;
        }
        premier = false;
      }
      total++;
    }
  }
  return total;
}

$("#remplacer").onclick = () => {
  const cherche = $("#cherche").value;
  if (!cherche.trim()) return;
  const n = remplacer(cherche, $("#par").value);
  $("#remplaces").textContent = n ? `${n} remplacement${n > 1 ? "s" : ""}` : "Introuvable";
  if (n) {
    analyser();
    planifier();
  }
};
$("#par").onkeydown = $("#cherche").onkeydown = (e) => {
  if (e.key === "Enter") $("#remplacer").click();
};

function imprimer() {
  const titre = document.title;
  document.title = cur.meta.title;
  window.print();
  document.title = titre;
}

$("#pdf").onclick = async () => {
  const b = $("#dl");
  b.disabled = true;
  b.textContent = "Création du PDF…";
  try {
    if (cur.modifie) await sauver();
    const r = await fetch(`/api/t/${cur.id}/download/pdf`);
    if (!r.ok) throw new Error();
    const nom = /filename\*=UTF-8''([^;]+)/.exec(r.headers.get("Content-Disposition") || "");
    const lien = document.createElement("a");
    lien.href = URL.createObjectURL(await r.blob());
    lien.download = nom ? decodeURIComponent(nom[1]) : cur.meta.title + ".pdf";
    lien.click();
    setTimeout(() => URL.revokeObjectURL(lien.href), 10000);
  } catch {
    imprimer();
  } finally {
    b.disabled = false;
    b.textContent = "Télécharger ▾";
  }
};

$("#pause").onclick = async () => {
  const on = !cur.meta.paused;
  await api(`/api/t/${cur.id}/pause?on=${on ? 1 : 0}`, { method: "POST" }).catch(() => {});
  cur.meta.paused = on;
  afficherMeta(cur.meta);
};

$("#annuler").onclick = async () => {
  if (!confirm("Annuler cette transcription ? Elle sera supprimée.")) return;
  couperAudio();
  await api(`/api/t/${cur.id}`, { method: "DELETE" }).catch(() => {});
  location.hash = "liste";
};

// Aide à la relecture : noms propres en vert, mots peu sûrs en rouge
const SEUIL = 0.5;
const FIN_PHRASE = /[.?!…:]["»”)]*$/;

function analyseActive() {
  try {
    return localStorage.getItem("analyse") !== "0";
  } catch {
    return true;
  }
}

function analyser() {
  $("#texte").classList.toggle("analyse", analyseActive());
  const noms = new Set(), debuts = [];
  let prev = null;
  for (const el of cur.els) {
    el.classList.remove("pn", "doute");
    const mot = el.textContent.trim().split(/['’]/).pop().replace(/^[^\p{L}]+|[^\p{L}-]+$/gu, "");
    if (mot.length > 1 && /^\p{Lu}/u.test(mot)) {
      const debut = !prev || prev.closest("p") !== el.closest("p") || FIN_PHRASE.test(prev.textContent.trim());
      if (debut) debuts.push([el, mot]);
      else {
        el.classList.add("pn");
        noms.add(mot);
      }
    }
    if (Number(el.dataset.p ?? 1) < SEUIL) el.classList.add("doute");
    prev = el;
  }
  for (const [el, mot] of debuts) if (noms.has(mot)) el.classList.add("pn");
}

$("#analyse").onclick = () => {
  try {
    localStorage.setItem("analyse", analyseActive() ? "0" : "1");
  } catch {}
  analyser();
  afficherMeta(cur.meta);
};

$("#lecteur").ontimeupdate = () => {
  const t = $("#lecteur").currentTime, st = cur.starts;
  let lo = 0, hi = st.length - 1, i = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (st[mid] <= t) { i = mid; lo = mid + 1; } else hi = mid - 1;
  }
  if (cur.on) cur.on.classList.remove("on");
  cur.on = cur.els[i] || null;
  if (cur.on) cur.on.classList.add("on");
};

$("#dl").onclick = (e) => {
  e.stopPropagation();
  $("#formats").hidden = !$("#formats").hidden;
};
document.addEventListener("click", () => ($("#formats").hidden = true));

function couperAudio() {
  const a = $("#lecteur");
  a.pause();
  a.removeAttribute("src");
  a.load();
}

$("#suppr-audio").onclick = async () => {
  if (!confirm("Supprimer l'audio pour libérer de la place ?\nLe texte est conservé, mais tu ne pourras plus écouter les passages.")) return;
  couperAudio();
  await api(`/api/t/${cur.id}/audio`, { method: "DELETE" }).catch(() => {});
  refresh();
};

$("#suppr").onclick = async () => {
  if (!confirm("Supprimer définitivement cette transcription ?")) return;
  couperAudio();
  await api(`/api/t/${cur.id}`, { method: "DELETE" }).catch(() => {});
  location.hash = "liste";
};

// Garde le serveur en vie tant qu'un onglet est ouvert
function ping() {
  fetch("/api/ping")
    .then(() => ($("#hors-ligne").hidden = true))
    .catch(() => {
      $("#hors-ligne").hidden = false;
      setTimeout(ping, 3000);
    });
}
ping();
setInterval(ping, 20000);

window.addEventListener("hashchange", route);
route();
