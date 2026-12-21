// Small helpers shared by every page.

async function api(method, url, body) {
  const opts = { method, headers: {} };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch (e) { /* no body */ }
  if (!r.ok) {
    let msg = (data && data.detail) || `Something went wrong (${r.status})`;
    if (Array.isArray(msg)) msg = "Please fill in every field.";
    throw new Error(msg);
  }
  return data;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

let toastTimer;
function toast(msg, isError) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "show" + (isError ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = ""), isError ? 5000 : 2500);
}

async function busy(btn, fn) {
  btn.setAttribute("aria-busy", "true");
  try { return await fn(); }
  catch (e) { toast(e.message, true); }
  finally { btn.removeAttribute("aria-busy"); }
}

async function copyText(text, label) {
  // The modern clipboard only works on https pages; most home installs are plain http,
  // so fall back to the older select-and-copy method.
  if (navigator.clipboard && window.isSecureContext) {
    try { await navigator.clipboard.writeText(text); toast(label || "Copied"); return; } catch (e) { /* fall through */ }
  }
  const t = document.createElement("textarea");
  t.value = text;
  t.setAttribute("readonly", "");
  t.style.cssText = "position:fixed;top:0;left:0;opacity:0;";
  document.body.appendChild(t);
  t.select();
  t.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
  document.body.removeChild(t);
  toast(ok ? (label || "Copied") : "Couldn't copy. Select the link and copy it yourself.", !ok);
}

function fmtDuration(sec) {
  if (!sec) return "";
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  return h ? `${h} hr ${m} min` : `${m} min`;
}

function fmtSize(bytes) {
  if (!bytes) return "";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0;
  while (bytes >= 1024 && i < u.length - 1) { bytes /= 1024; i++; }
  return `${bytes.toFixed(i > 1 ? 1 : 0)} ${u[i]}`;
}

async function signOut() {
  await api("POST", "/api/logout").catch(() => {});
  location.href = "/login";
}

function showLocalNote(el, isAdmin) {
  el.innerHTML = "<b>This link only works on your home network.</b> Podcast apps fetch feeds over the internet, so they can't reach it. " +
    (isAdmin
      ? 'Set the address people use to reach Earbook from outside in <a href="/settings#general">Settings, Public address</a>, for example <code>http://your-home-ip:5566</code> or your own domain.'
      : "Ask whoever runs this Earbook to set its public address.");
  el.classList.remove("hidden");
}
