// Book cards and the book details sheet, used by Home and Library.

let ME = null;
async function loadMe() { if (!ME) ME = await api("GET", "/api/me"); return ME; }

const ICONS = {
  audiobook: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4" height="7" rx="1.5"/><rect x="17" y="14" width="4" height="7" rx="1.5"/></svg>',
  ebook: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5.5C5.5 4 9 4 12 6c3-2 6.5-2 9-.5V19c-2.5-1.5-6-1.5-9 .5-3-2-6.5-2-9-.5z"/><path d="M12 6v13.5"/></svg>',
};

function coverHtml(b, cls) {
  const label = b.type === "audiobook" ? "Audiobook" : "Ebook";
  return `<div class="coverwrap ${cls || ""}"><img class="cover" loading="lazy" alt="" src="${b.cover}">
    <span class="kind" title="${label}" aria-label="${label}">${ICONS[b.type]}</span></div>`;
}

function bookCard(b) {
  const el = document.createElement("button");
  el.className = "book";
  el.type = "button";
  el.innerHTML = `${coverHtml(b)}
    <div class="t">${esc(b.title)}</div>
    <div class="a">${esc(b.author || "Unknown author")}</div>`;
  el.addEventListener("click", () => openBook(b));
  return el;
}

function bookDialog() {
  let d = document.getElementById("book-dialog");
  if (!d) {
    d = document.createElement("dialog");
    d.id = "book-dialog";
    d.addEventListener("click", e => { if (e.target === d) d.close(); });
    document.body.appendChild(d);
  }
  return d;
}

async function openBook(b) {
  const me = await loadMe();
  const d = bookDialog();
  const isAudio = b.type === "audiobook";
  const meta = [
    b.series ? `${esc(b.series)}${b.series_number ? " #" + b.series_number : ""}` : "",
    b.year || "",
    isAudio ? fmtDuration(b.duration) : "",
    fmtSize(b.size),
  ].filter(Boolean).join(" · ");
  d.innerHTML = `
    <div style="position:relative">
      <button class="btn ghost x" aria-label="Close" onclick="this.closest('dialog').close()">✕</button>
      <div class="sheet">
        <div>
          <img class="cover" id="sheet-cover" src="${b.cover}" alt="">
          ${me.is_admin ? `<div class="row" style="margin-top:.6rem;justify-content:center">
            <label class="btn ghost sm" style="cursor:pointer">Change cover<input type="file" accept="image/*" hidden id="cover-file"></label>
          </div>` : ""}
        </div>
        <div>
          <div class="row" style="margin-bottom:.4rem"><span class="tag">${esc(b.format)}</span><span class="tag">${isAudio ? "Audiobook" : "Ebook"}</span></div>
          <h2 style="font-size:1.4rem">${esc(b.title)}</h2>
          <p class="muted" style="margin-bottom:.3rem">${esc(b.author || "Unknown author")}</p>
          <div class="meta">${meta}</div>
          <div class="row" style="margin-bottom:1rem">
            <a class="btn primary" href="/api/${isAudio ? "audiobooks" : "ebooks"}/${b.id}/download">Download</a>
            ${!isAudio && me.send_to_kindle ? `<button class="btn" id="kindle-btn">Send to Kindle</button>` : ""}
          </div>
          <div id="kindle-area"></div>
          <div id="file-notes"></div>
          <div class="desc">${b.description ? esc(stripTags(b.description)) : ""}</div>
        </div>
      </div>
    </div>`;
  d.showModal();

  if (isAudio) {
    api("GET", `/api/audiobooks/${b.id}`).then(info => {
      const notes = [];
      if (info.name_mismatch) notes.push(`This file is named <b>${esc(info.file_name)}</b> but is really ${esc(info.real_type)}. Earbook sends it with the right type, so it still plays.`);
      if (!info.streams_quickly) notes.push(`This file's index is at the end, so some players download the whole book before they start playing. If you use <a href="https://github.com/theprinceofspace/binder#fixing-books-bound-before-101" target="_blank" rel="noopener">Binder</a>, its fix command moves the index to the front.`);
      document.getElementById("file-notes").innerHTML = notes.map(n => `<div class="note" style="margin-bottom:.8rem">${n}</div>`).join("");
    }).catch(() => {});
  }

  const kb = document.getElementById("kindle-btn");
  if (kb) kb.addEventListener("click", () => showKindle(b, me));

  const cf = document.getElementById("cover-file");
  if (cf) cf.addEventListener("change", async () => {
    const fd = new FormData();
    fd.append("file", cf.files[0]);
    try {
      await api("POST", `/api/covers/${b.type}/${b.id}`, fd);
      const fresh = `${b.cover}?t=${Date.now()}`;
      document.getElementById("sheet-cover").src = fresh;
      document.querySelectorAll(`img[src^="${b.cover}"]`).forEach(i => (i.src = fresh));
      toast("Cover updated");
    } catch (e) { toast(e.message, true); }
  });
}

function showKindle(b, me) {
  const area = document.getElementById("kindle-area");
  area.innerHTML = `
    <div class="note" style="margin-bottom:1rem">
      <label class="field" style="margin-bottom:.6rem"><span>Your Kindle address</span>
        <input type="email" id="kindle-email" placeholder="name@kindle.com" value="${esc(me.kindle_email)}"></label>
      ${me.kindle_email ? "" : `<p class="small muted">First time? Add <b>${esc(me.kindle_sender)}</b> to your approved senders at
        <a href="https://www.amazon.com/myk" target="_blank" rel="noopener">amazon.com/myk</a> (Preferences, Personal Document Settings).</p>`}
      <button class="btn primary sm" id="kindle-send">Send</button>
    </div>`;
  document.getElementById("kindle-send").addEventListener("click", e => busy(e.target, async () => {
    const email = document.getElementById("kindle-email").value.trim();
    const r = await api("POST", `/api/ebooks/${b.id}/send-to-kindle`, { kindle_email: email });
    ME.kindle_email = email;
    toast(r.message || "Sent");
    area.innerHTML = "";
  }));
}

function stripTags(s) {
  const t = document.createElement("div");
  t.innerHTML = s;
  return t.textContent || "";
}
