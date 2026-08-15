// filigranebuster — webui/app.js
// Python (gui.py / class GuiApp) is the single source of truth. This file
// only renders the snapshots it pushes via window.__render(state) and turns
// user gestures into window.pywebview.api.<method>(...) calls — same split
// as the Générateur de tokens app (webview + js_api, Python owns state).

(function () {
  const $ = (id) => document.getElementById(id);

  let state = null;          // last snapshot from Python
  let currentRect = null;    // {x,y,w,h} in ORIGINAL image pixels — mirrors state.rect
  let paramsDebounce = null;

  // ---- toast ---------------------------------------------------------
  let toastTimer = null;
  function toast(message) {
    const el = $('toast');
    el.textContent = message;
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 3500);
  }

  // ---- selection geometry ---------------------------------------------
  function imgRect() {
    return $('preview-img').getBoundingClientRect();
  }

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  // Natural-pixel rect -> CSS-px rect relative to the displayed image, and
  // paint it. Called after image load, window resize, or a state refresh.
  function syncSelDisplay() {
    // #sel-layer's own visibility is owned by render() (tied to whether an
    // image is loaded) — it must stay interactive even with no rect yet, so
    // the user can draw the first one. Only the drawn box is toggled here.
    const box = $('sel-rect');
    if (!currentRect || !state || !state.current) {
      box.classList.add('hidden');
      return;
    }
    const img = $('preview-img');
    if (img.classList.contains('hidden') || !img.naturalWidth) return;
    const r = imgRect();
    const s = r.width / state.current.naturalW;
    box.classList.remove('hidden');
    box.style.left = (currentRect.x * s) + 'px';
    box.style.top = (currentRect.y * s) + 'px';
    box.style.width = (currentRect.w * s) + 'px';
    box.style.height = (currentRect.h * s) + 'px';
  }

  function cssRectToNatural(cssRect) {
    const r = imgRect();
    const s = state.current.naturalW / r.width;
    return {
      x: Math.round(cssRect.x * s),
      y: Math.round(cssRect.y * s),
      w: Math.round(cssRect.w * s),
      h: Math.round(cssRect.h * s),
    };
  }

  // ---- drag-to-select / move / resize ----------------------------------
  const drag = { active: false, mode: null, corner: null, anchor: null, grabDX: 0, grabDY: 0, cssRect: null };

  function pointerCss(e) {
    const r = imgRect();
    return { x: clamp(e.clientX - r.left, 0, r.width), y: clamp(e.clientY - r.top, 0, r.height) };
  }

  function insideCssRect(p, rect) {
    return p.x >= rect.x && p.x <= rect.x + rect.w && p.y >= rect.y && p.y <= rect.y + rect.h;
  }

  function currentCssRect() {
    if (!currentRect) return null;
    const r = imgRect();
    const s = r.width / state.current.naturalW;
    return { x: currentRect.x * s, y: currentRect.y * s, w: currentRect.w * s, h: currentRect.h * s };
  }

  function paintCssRect(rect) {
    const box = $('sel-rect');
    box.classList.remove('hidden');
    box.style.left = rect.x + 'px';
    box.style.top = rect.y + 'px';
    box.style.width = Math.max(0, rect.w) + 'px';
    box.style.height = Math.max(0, rect.h) + 'px';
  }

  async function commitRect(cssRect) {
    const r = imgRect();
    const norm = {
      x: Math.min(cssRect.x, cssRect.x + cssRect.w),
      y: Math.min(cssRect.y, cssRect.y + cssRect.h),
      w: Math.abs(cssRect.w),
      h: Math.abs(cssRect.h),
    };
    norm.x = clamp(norm.x, 0, r.width);
    norm.y = clamp(norm.y, 0, r.height);
    norm.w = clamp(norm.w, 0, r.width - norm.x);
    norm.h = clamp(norm.h, 0, r.height - norm.y);
    if (norm.w < 4 || norm.h < 4) return;
    currentRect = cssRectToNatural(norm);
    paintCssRect(norm);
    try {
      await window.pywebview.api.set_rect(currentRect.x, currentRect.y, currentRect.w, currentRect.h);
      updateRunEnabled();
      refreshPreview();
    } catch (err) { /* toasted by the api_method wrapper */ }
  }

  function onSelMouseDown(e) {
    if (!state || !state.current) return;
    const handle = e.target.closest('.handle');
    const p = pointerCss(e);
    const existing = currentCssRect();
    if (handle) {
      drag.mode = 'resize';
      drag.corner = handle.dataset.corner;
      drag.cssRect = existing;
      drag.active = true;
    } else if (existing && insideCssRect(p, existing)) {
      drag.mode = 'move';
      drag.cssRect = existing;
      drag.grabDX = p.x - existing.x;
      drag.grabDY = p.y - existing.y;
      drag.active = true;
    } else {
      drag.mode = 'draw';
      drag.anchor = p;
      drag.cssRect = { x: p.x, y: p.y, w: 0, h: 0 };
      drag.active = true;
      paintCssRect(drag.cssRect);
    }
    e.preventDefault();
  }

  function onWindowMouseMove(e) {
    if (!drag.active) return;
    const p = pointerCss(e);
    const r = imgRect();
    if (drag.mode === 'draw') {
      const x0 = Math.min(drag.anchor.x, p.x), x1 = Math.max(drag.anchor.x, p.x);
      const y0 = Math.min(drag.anchor.y, p.y), y1 = Math.max(drag.anchor.y, p.y);
      drag.cssRect = { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
    } else if (drag.mode === 'move') {
      const w = drag.cssRect.w, h = drag.cssRect.h;
      const nx = clamp(p.x - drag.grabDX, 0, r.width - w);
      const ny = clamp(p.y - drag.grabDY, 0, r.height - h);
      drag.cssRect = { x: nx, y: ny, w, h };
    } else if (drag.mode === 'resize') {
      let { x, y, w, h } = drag.cssRect;
      let x2 = x + w, y2 = y + h;
      if (drag.corner.includes('w')) x = p.x; else x2 = p.x;
      if (drag.corner.includes('n')) y = p.y; else y2 = p.y;
      drag.cssRect = { x: Math.min(x, x2), y: Math.min(y, y2), w: Math.abs(x2 - x), h: Math.abs(y2 - y) };
    }
    paintCssRect(drag.cssRect);
  }

  function onWindowMouseUp() {
    if (!drag.active) return;
    drag.active = false;
    commitRect(drag.cssRect);
  }

  // ---- rendering ---------------------------------------------------------
  function render(s) {
    state = s;
    currentRect = s.rect ? { x: s.rect[0], y: s.rect[1], w: s.rect[2], h: s.rect[3] } : null;

    // Ne pas écraser une saisie en cours si l'utilisateur est en train de
    // taper/coller dans le champ au moment où un état arrive (ex: pendant
    // qu'un traitement de lot pousse des mises à jour de progression).
    if (document.activeElement !== $('input-dir')) $('input-dir').value = s.inputDir || '';
    if (document.activeElement !== $('output-dir')) $('output-dir').value = s.outputDir || '';

    const img = $('preview-img');
    const empty = $('viewport-empty');
    const title = $('viewport-title');
    if (s.current) {
      title.textContent = `${s.current.fileName}  (${s.current.index + 1}/${s.current.count})`;
      if (s.current.skipped) {
        const tag = document.createElement('span');
        tag.className = 'skip-tag';
        tag.textContent = '— ignorée';
        title.appendChild(tag);
      }
      img.src = s.current.dataUri;
      img.classList.remove('hidden');
      img.classList.toggle('skipped', !!s.current.skipped);
      empty.classList.add('hidden');
      $('sel-layer').classList.remove('hidden');
      $('btn-prev').disabled = s.current.index <= 0;
      $('btn-next').disabled = s.current.index >= s.current.count - 1;
      $('btn-skip').textContent = s.current.skipped ? 'Réactiver cette image (S)' : 'Ne pas traiter cette image (S)';
      $('btn-skip').classList.toggle('active', !!s.current.skipped);
      $('btn-skip').disabled = false;
    } else {
      title.textContent = s.fileCount ? 'Chargement…' : 'Aucune image';
      img.classList.add('hidden');
      empty.classList.remove('hidden');
      $('btn-prev').disabled = true;
      $('btn-next').disabled = true;
      $('sel-layer').classList.add('hidden');
      $('btn-skip').disabled = true;
      $('btn-skip').classList.remove('active');
    }

    document.querySelector(`input[name="mode"][value="${s.mode}"]`).checked = true;
    $('color-fields').classList.toggle('hidden', s.mode !== 'auto');
    $('mode-hint').textContent = s.mode === 'rect'
      ? "La zone dessinée est effacée telle quelle sur toutes les images du dossier."
      : "La détection automatique cherche le filigrane à l'intérieur de la zone dessinée (ou dans toute l'image si aucune zone n'est dessinée).";

    $('color-min').value = s.params.colorMin;
    $('color-min-label').textContent = s.params.colorMin;
    $('color-max').value = s.params.colorMax;
    $('color-max-label').textContent = s.params.colorMax;
    $('inpaint-radius').value = s.params.inpaintRadius;
    $('inpaint-radius-label').textContent = s.params.inpaintRadius + ' px';

    $('progress-group').classList.toggle('hidden', !s.running);
    if (s.running) {
      const pct = s.progressTotal ? Math.round((100 * s.progressDone) / s.progressTotal) : 0;
      $('progress-fill').style.width = pct + '%';
      $('progress-label').textContent = `${s.progressDone} / ${s.progressTotal}`;
    }

    $('btn-run').textContent = s.running ? 'Traitement en cours…' : 'Traiter le dossier';
    $('btn-open-output').disabled = !s.outputDir;

    if (s.lastResult) {
      const skipNote = s.lastResult.skipCount ? `, ${s.lastResult.skipCount} ignorée(s)` : '';
      $('result-summary').textContent =
        `Terminé : ${s.lastResult.okCount}/${s.lastResult.total} image(s) écrite(s)${skipNote} dans ${s.lastResult.outDir}`;
    } else {
      $('result-summary').textContent = '';
    }

    updateRunEnabled();
    requestAnimationFrame(syncSelDisplay);
  }

  function updateRunEnabled() {
    if (!state) return;
    const currentSkipped = !!(state.current && state.current.skipped);
    const needsRect = state.mode === 'rect' && !currentRect && !currentSkipped;
    $('btn-run').disabled = state.running || !state.inputDir || !state.outputDir || !state.fileCount || needsRect;
  }

  function setPreview(payload) {
    const img = $('result-img');
    const placeholder = $('result-placeholder');
    if (payload.afterUri) {
      img.src = payload.afterUri;
      img.classList.remove('hidden');
      placeholder.classList.add('hidden');
      $('pixels-label').textContent = `${payload.pixels.toLocaleString('fr-FR')} px effacé(s)`;
    } else {
      img.classList.add('hidden');
      placeholder.classList.remove('hidden');
      $('pixels-label').textContent = payload.pixels === 0 ? 'aucune zone détectée' : '—';
    }
  }

  window.__render = render;
  window.__toast = toast;
  window.__setPreview = setPreview;

  async function refreshPreview() {
    try { await window.pywebview.api.update_preview(); } catch (err) { /* toasted */ }
  }

  async function toggleSkip() {
    if (!state || !state.current) return;
    try {
      await window.pywebview.api.toggle_skip();
    } catch (err) { return; /* toasted */ }
    state.current.skipped = !state.current.skipped;
    state.skippedCount = (state.skippedCount || 0) + (state.current.skipped ? 1 : -1);
    render(state);
  }

  // ---- wiring --------------------------------------------------------
  function wire() {
    $('btn-pick-input').addEventListener('click', () => window.pywebview.api.pick_input_dir());
    $('btn-pick-output').addEventListener('click', () => window.pywebview.api.pick_output_dir());
    $('btn-open-output').addEventListener('click', () => window.pywebview.api.open_output_dir());

    $('input-dir').addEventListener('change', (e) => window.pywebview.api.set_input_dir(e.target.value));
    $('input-dir').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.target.blur(); });
    $('output-dir').addEventListener('change', (e) => window.pywebview.api.set_output_dir(e.target.value));
    $('output-dir').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.target.blur(); });

    $('btn-prev').addEventListener('click', () => {
      if (state && state.current) window.pywebview.api.go_to(state.current.index - 1);
    });
    $('btn-next').addEventListener('click', () => {
      if (state && state.current) window.pywebview.api.go_to(state.current.index + 1);
    });

    $('btn-clear-rect').addEventListener('click', async () => {
      currentRect = null;
      $('sel-rect').classList.add('hidden');
      await window.pywebview.api.clear_rect();
      updateRunEnabled();
      refreshPreview();
    });

    $('btn-skip').addEventListener('click', toggleSkip);
    window.addEventListener('keydown', (e) => {
      if (e.key.toLowerCase() !== 's' || e.ctrlKey || e.metaKey || e.altKey) return;
      const tag = document.activeElement ? document.activeElement.tagName : '';
      if (tag === 'INPUT' || tag === 'TEXTAREA') return;
      if (!state || !state.current) return;
      e.preventDefault();
      toggleSkip();
    });

    document.querySelectorAll('input[name="mode"]').forEach((r) => {
      r.addEventListener('change', async (e) => {
        await window.pywebview.api.set_mode(e.target.value);
        state.mode = e.target.value;
        $('color-fields').classList.toggle('hidden', state.mode !== 'auto');
        $('mode-hint').textContent = state.mode === 'rect'
          ? "La zone dessinée est effacée telle quelle sur toutes les images du dossier."
          : "La détection automatique cherche le filigrane à l'intérieur de la zone dessinée (ou dans toute l'image si aucune zone n'est dessinée).";
        updateRunEnabled();
        refreshPreview();
      });
    });

    function pushParams() {
      clearTimeout(paramsDebounce);
      paramsDebounce = setTimeout(async () => {
        await window.pywebview.api.set_params({
          colorMin: Number($('color-min').value),
          colorMax: Number($('color-max').value),
          inpaintRadius: Number($('inpaint-radius').value),
        });
        refreshPreview();
      }, 150);
    }
    $('color-min').addEventListener('input', () => { $('color-min-label').textContent = $('color-min').value; pushParams(); });
    $('color-max').addEventListener('input', () => { $('color-max-label').textContent = $('color-max').value; pushParams(); });
    $('inpaint-radius').addEventListener('input', () => { $('inpaint-radius-label').textContent = $('inpaint-radius').value + ' px'; pushParams(); });

    $('btn-refresh-preview').addEventListener('click', refreshPreview);

    $('btn-run').addEventListener('click', async () => {
      try { await window.pywebview.api.run_batch(); } catch (err) { /* toasted */ }
    });

    $('sel-layer').addEventListener('mousedown', onSelMouseDown);
    window.addEventListener('mousemove', onWindowMouseMove);
    window.addEventListener('mouseup', onWindowMouseUp);
    window.addEventListener('resize', () => requestAnimationFrame(syncSelDisplay));
    $('preview-img').addEventListener('load', () => requestAnimationFrame(syncSelDisplay));
  }

  document.addEventListener('DOMContentLoaded', wire);
})();
