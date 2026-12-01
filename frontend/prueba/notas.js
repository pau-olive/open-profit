// notas.js - Cuaderno de notas por usuario
// Pizarra con dibujo (canvas) y texto, almacenamiento permanente en el servidor
// Tecla T = modo texto | Tecla P = modo lapiz | Tecla E = borrador

(() => {
    'use strict';

    /* ── Helpers de API ─────────────────────────────────────────────────── */
    function apiBase() { return (window.BACKEND_URL || '/api') + '/notas'; }

    async function apiFetch(path, opts = {}) {
        const token = window.KS_AUTH?.getToken?.() || '';
        const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
        if (token) headers['Authorization'] = 'Bearer ' + token;
        const res = await fetch(apiBase() + path, { ...opts, headers });
        if (!res.ok) throw new Error('Error ' + res.status);
        if (res.status === 204) return null;
        return res.json();
    }

    /* ── Estado global ──────────────────────────────────────────────────── */
    let notas = [];
    let notaActual = null;          // nota que está en el editor
    let guardadoPendiente = null;   // timeout de autoguardado
    let modo = 'lapiz';             // 'lapiz' | 'texto' | 'borrador' | 'select'
    let dibujando = false;
    let trazos = [];                // array de {color,width,points} o {type:'image',...}
    let trazoActual = null;
    let colorActual = '#1e3a5f';
    let grosor = 3;
    let selectedImageIdx = null;    // índice en trazos de imagen seleccionada
    let imgInteraction = null;      // {type, startX, startY, origImg, anchorWorld}
    const imgCache = new Map();     // src → HTMLImageElement (ya cargado)

    /* ── Crear estructura HTML del modal ─────────────────────────────────── */
    function crearModalHTML() {
        const modal = document.createElement('div');
        modal.id = 'notas-modal';
        modal.innerHTML = `
<div class="nm-overlay" id="nm-overlay">
  <div class="nm-panel">
    <div class="nm-header">
      <span class="nm-title">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align:-4px;margin-right:6px"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg>Mis Notas
      </span>
      <div class="nm-header-actions">
        <button class="nm-btn nm-btn-new" id="nm-btn-nueva">+ Nueva nota</button>
        <button class="nm-btn nm-btn-close" id="nm-btn-cerrar" title="Cerrar">&times;</button>
      </div>
    </div>
    <div class="nm-body" id="nm-body">
      <div class="nm-loading" id="nm-loading">Cargando notas...</div>
      <div class="nm-tablero" id="nm-tablero"></div>
    </div>
  </div>
</div>
<!-- Editor de nota individual -->
<div class="nm-editor-overlay" id="nm-editor-overlay" style="display:none">
  <div class="nm-editor">
    <div class="nm-editor-top">
      <button class="nm-btn nm-btn-back" id="nm-btn-back">&#8592; Volver</button>
      <input class="nm-titulo-input" id="nm-titulo-input" type="text" maxlength="100" placeholder="Titulo de la nota...">
      <div class="nm-editor-tools">
        <button class="nm-tool" id="nm-tool-select" title="Seleccionar imagen (S)">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 3l14 9-7 1-3 6L5 3z"/></svg>
        </button>
        <button class="nm-tool active" id="nm-tool-lapiz" title="Lapiz (P)">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>
        </button>
        <button class="nm-tool" id="nm-tool-texto" title="Texto (T)">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="4 7 4 4 20 4 20 7"/><line x1="9" y1="20" x2="15" y2="20"/><line x1="12" y1="4" x2="12" y2="20"/></svg>
        </button>
        <button class="nm-tool" id="nm-tool-borrador" title="Borrador (E)">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 20H7L3 16l13-13 6 6-2 11z"/><line x1="6" y1="14" x2="18" y2="14"/></svg>
        </button>
        <input type="color" id="nm-color-picker" value="#1e3a5f" title="Color" class="nm-color-input">
        <select id="nm-grosor" class="nm-grosor-sel" title="Grosor">
          <option value="2">Fino</option>
          <option value="4" selected>Normal</option>
          <option value="8">Grueso</option>
          <option value="16">Extra</option>
        </select>
        <button class="nm-tool nm-tool-danger" id="nm-tool-limpiar" title="Limpiar dibujo">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4h6v2"/></svg>
        </button>
      </div>
      <div class="nm-editor-right">
        <button class="nm-btn nm-btn-save" id="nm-btn-save">Guardar</button>
        <button class="nm-btn nm-btn-danger" id="nm-btn-delete">Eliminar</button>
      </div>
    </div>
    <div class="nm-editor-area">
      <canvas id="nm-canvas"></canvas>
      <textarea id="nm-textarea" class="nm-textarea" placeholder="Escribe aqui tu nota..."></textarea>
    </div>
  </div>
</div>`;
        document.body.appendChild(modal);
    }

    /* ── Abrir / cerrar modal principal ─────────────────────────────────── */
    function abrirModalNotas() {
        document.getElementById('notas-modal').style.display = 'block';
        document.getElementById('nm-overlay').style.display = 'flex';
        cargarNotas();
    }

    function cerrarModalNotas() {
        document.getElementById('nm-overlay').style.display = 'none';
        document.getElementById('notas-modal').style.display = 'none';
    }

    /* ── Cargar y renderizar notas ──────────────────────────────────────── */
    async function cargarNotas() {
        document.getElementById('nm-loading').style.display = 'block';
        document.getElementById('nm-tablero').style.display = 'none';
        try {
            notas = await apiFetch('/');
        } catch {
            notas = [];
        }
        document.getElementById('nm-loading').style.display = 'none';
        document.getElementById('nm-tablero').style.display = 'grid';
        renderizarTablero();
    }

    function renderizarTablero() {
        const tablero = document.getElementById('nm-tablero');
        tablero.innerHTML = '';

        if (notas.length === 0) {
            tablero.innerHTML = '<div class="nm-vacio">No tienes notas aun. Pulsa "+ Nueva nota" para empezar.</div>';
            return;
        }

        notas.forEach(nota => {
            const card = document.createElement('div');
            card.className = 'nm-card';
            card.dataset.id = nota.id;

            // Mini canvas
            const miniCanvas = document.createElement('canvas');
            miniCanvas.className = 'nm-card-canvas';
            miniCanvas.width = 220;
            miniCanvas.height = 120;
            setTimeout(() => dibujarMiniCanvas(miniCanvas, nota.canvas_data), 0);

            const titulo = document.createElement('div');
            titulo.className = 'nm-card-titulo';
            titulo.textContent = nota.titulo || 'Sin titulo';

            const texto = document.createElement('div');
            texto.className = 'nm-card-texto';
            texto.textContent = (nota.texto || '').slice(0, 80);

            const fecha = document.createElement('div');
            fecha.className = 'nm-card-fecha';
            fecha.textContent = new Date(nota.updated_at).toLocaleDateString('es-ES', { day:'2-digit', month:'short', year:'numeric' });

            const btnDel = document.createElement('button');
            btnDel.className = 'nm-card-del';
            btnDel.title = 'Eliminar nota';
            btnDel.innerHTML = '&times;';
            btnDel.addEventListener('click', async e => {
                e.stopPropagation();
                if (!confirm('Eliminar esta nota?')) return;
                await apiFetch('/' + nota.id, { method: 'DELETE' });
                notas = notas.filter(n => n.id !== nota.id);
                renderizarTablero();
            });

            card.appendChild(miniCanvas);
            card.appendChild(titulo);
            card.appendChild(texto);
            card.appendChild(fecha);
            card.appendChild(btnDel);
            card.addEventListener('click', () => abrirEditor(nota));
            tablero.appendChild(card);
        });
    }

    function dibujarMiniCanvas(canvas, canvasDataStr) {
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#fffef0';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        if (!canvasDataStr) return;
        try {
            const strokes = JSON.parse(canvasDataStr);
            const scaleX = canvas.width / 800;
            const scaleY = canvas.height / 500;
            strokes.forEach(s => {
                if (s.type === 'image') {
                    const drawIt = img => {
                        ctx.save();
                        const cx = (s.x + s.w / 2) * scaleX, cy = (s.y + s.h / 2) * scaleY;
                        ctx.translate(cx, cy);
                        ctx.rotate(s.rotation || 0);
                        ctx.drawImage(img, -s.w * scaleX / 2, -s.h * scaleY / 2, s.w * scaleX, s.h * scaleY);
                        ctx.restore();
                    };
                    const cached = imgCache.get(s.src);
                    if (cached) { drawIt(cached); }
                    else {
                        const img = new Image();
                        img.onload = () => { imgCache.set(s.src, img); drawIt(img); };
                        img.src = s.src;
                    }
                    return;
                }
                if (!s.points || s.points.length < 2) return;
                ctx.beginPath();
                ctx.strokeStyle = s.color;
                ctx.lineWidth = Math.max(1, s.width * Math.min(scaleX, scaleY));
                ctx.lineCap = 'round';
                ctx.lineJoin = 'round';
                ctx.moveTo(s.points[0].x * scaleX, s.points[0].y * scaleY);
                s.points.slice(1).forEach(p => ctx.lineTo(p.x * scaleX, p.y * scaleY));
                ctx.stroke();
            });
        } catch { /* ignore malformed data */ }
    }

    /* ── Editor de nota ─────────────────────────────────────────────────── */
    function abrirEditor(nota) {
        notaActual = JSON.parse(JSON.stringify(nota)); // copia
        trazos = [];
        try { trazos = JSON.parse(nota.canvas_data || '[]'); } catch { trazos = []; }

        document.getElementById('nm-editor-overlay').style.display = 'flex';
        document.getElementById('nm-titulo-input').value = nota.titulo || '';
        document.getElementById('nm-textarea').value = nota.texto || '';

        selectedImageIdx = null;
        imgInteraction = null;
        // Precargar imágenes al cache antes de que el usuario interactúe
        trazos.forEach(s => {
            if (s.type !== 'image' || imgCache.has(s.src)) return;
            const img = new Image();
            img.onload = () => { imgCache.set(s.src, img); redrawCanvas(); };
            img.src = s.src;
        });
        setModo('texto');
        setTimeout(() => initCanvas(), 50);
    }

    function cerrarEditor() {
        document.getElementById('nm-editor-overlay').style.display = 'none';
        notaActual = null;
        if (guardadoPendiente) { clearTimeout(guardadoPendiente); guardadoPendiente = null; }
    }

    /* ── Canvas ─────────────────────────────────────────────────────────── */
    function initCanvas() {
        const canvas = document.getElementById('nm-canvas');
        const area = canvas.parentElement;
        canvas.width = area.clientWidth || 800;
        canvas.height = area.clientHeight || 500;
        bindCanvasEvents(canvas);
        redrawCanvas(); // después de bindCanvasEvents para dibujar sobre el canvas final
    }

    function redrawCanvas() {
        const canvas = document.getElementById('nm-canvas');
        if (!canvas) return;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#fffef0';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        trazos.forEach(s => drawStroke(ctx, s, 1, 1));
        if (selectedImageIdx !== null && trazos[selectedImageIdx]) {
            drawImageHandles(ctx, trazos[selectedImageIdx]);
        }
    }

    /* ── Helpers para imágenes seleccionables ────────────────────────────── */
    function getWorldCorner(img, corner) {
        const cx = img.x + img.w / 2, cy = img.y + img.h / 2;
        const rot = img.rotation || 0;
        const cos = Math.cos(rot), sin = Math.sin(rot);
        const offsets = { TL: [-1, -1], TR: [1, -1], BL: [-1, 1], BR: [1, 1] };
        const [sx, sy] = offsets[corner];
        const lx = sx * img.w / 2, ly = sy * img.h / 2;
        return { x: cx + cos * lx - sin * ly, y: cy + sin * lx + cos * ly };
    }

    function getImageHandleHit(px, py, img) {
        const cx = img.x + img.w / 2, cy = img.y + img.h / 2;
        const rot = img.rotation || 0;
        const cos = Math.cos(-rot), sin = Math.sin(-rot);
        const lx = cos * (px - cx) - sin * (py - cy);
        const ly = sin * (px - cx) + cos * (py - cy);
        const hs = 12;
        // Mango de rotación (arriba del centro, 35px)
        if (Math.hypot(lx, ly + img.h / 2 + 35) <= hs) return 'rotate';
        // Botón borrar (× en esquina TR)
        if (Math.hypot(lx - img.w / 2, ly + img.h / 2) <= hs) return 'delete';
        // Esquinas de resize (sin TR, que es el botón borrar)
        const corners = [
            [-img.w / 2, -img.h / 2, 'resize-TL'],
            [-img.w / 2,  img.h / 2, 'resize-BL'],
            [ img.w / 2,  img.h / 2, 'resize-BR'],
        ];
        for (const [hx, hy, name] of corners) {
            if (Math.abs(lx - hx) <= hs && Math.abs(ly - hy) <= hs) return name;
        }
        // Dentro de la imagen → mover
        if (lx >= -img.w / 2 && lx <= img.w / 2 && ly >= -img.h / 2 && ly <= img.h / 2) return 'move';
        return null;
    }

    function drawImageHandles(ctx, img) {
        const cx = img.x + img.w / 2, cy = img.y + img.h / 2;
        const rot = img.rotation || 0;
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(rot);
        // Borde de selección
        ctx.strokeStyle = '#27ae60';
        ctx.lineWidth = 2;
        ctx.setLineDash([5, 3]);
        ctx.strokeRect(-img.w / 2, -img.h / 2, img.w, img.h);
        ctx.setLineDash([]);
        // Línea al mango de rotación
        ctx.beginPath();
        ctx.moveTo(0, -img.h / 2);
        ctx.lineTo(0, -img.h / 2 - 25);
        ctx.stroke();
        // Mango de rotación
        ctx.beginPath();
        ctx.arc(0, -img.h / 2 - 35, 8, 0, Math.PI * 2);
        ctx.fillStyle = 'white';
        ctx.fill();
        ctx.strokeStyle = '#27ae60';
        ctx.lineWidth = 2;
        ctx.stroke();
        // Botón borrar (× rojo en esquina superior derecha)
        ctx.beginPath();
        ctx.arc(img.w / 2, -img.h / 2, 10, 0, Math.PI * 2);
        ctx.fillStyle = '#dc2626';
        ctx.fill();
        ctx.fillStyle = 'white';
        ctx.font = 'bold 14px sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('×', img.w / 2, -img.h / 2);
        // Esquinas de resize (3 esquinas — la TR la ocupa el botón borrar)
        const hs = 6;
        [[-img.w/2,-img.h/2],[-img.w/2,img.h/2],[img.w/2,img.h/2]].forEach(([hx, hy]) => {
            ctx.fillStyle = 'white';
            ctx.strokeStyle = '#27ae60';
            ctx.lineWidth = 2;
            ctx.fillRect(hx - hs, hy - hs, hs * 2, hs * 2);
            ctx.strokeRect(hx - hs, hy - hs, hs * 2, hs * 2);
        });
        ctx.restore();
    }

    function drawStroke(ctx, s, sx, sy) {
        if (s.type === 'image') {
            const cached = imgCache.get(s.src);
            if (cached) {
                // Imagen ya cargada → dibuja síncronamente, sin parpadeo
                ctx.save();
                const cx = (s.x + s.w / 2) * sx, cy = (s.y + s.h / 2) * sy;
                ctx.translate(cx, cy);
                ctx.rotate(s.rotation || 0);
                ctx.drawImage(cached, -s.w * sx / 2, -s.h * sy / 2, s.w * sx, s.h * sy);
                ctx.restore();
            } else {
                // Primera vez: carga y al terminar redibuja
                const img = new Image();
                img.onload = () => { imgCache.set(s.src, img); redrawCanvas(); };
                img.src = s.src;
            }
            return;
        }
        if (!s.points || s.points.length < 1) return;
        ctx.beginPath();
        ctx.strokeStyle = s.color;
        ctx.lineWidth = s.width;
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        if (s.points.length === 1) {
            ctx.arc(s.points[0].x * sx, s.points[0].y * sy, s.width / 2, 0, Math.PI * 2);
            ctx.fillStyle = s.color;
            ctx.fill();
            return;
        }
        ctx.moveTo(s.points[0].x * sx, s.points[0].y * sy);
        s.points.slice(1).forEach(p => ctx.lineTo(p.x * sx, p.y * sy));
        ctx.stroke();
    }

    function getPos(canvas, e) {
        const r = canvas.getBoundingClientRect();
        const src = e.touches ? e.touches[0] : e;
        return { x: src.clientX - r.left, y: src.clientY - r.top };
    }

    function bindCanvasEvents(canvas) {
        // remove old listeners by replacing with clone
        const fresh = canvas.cloneNode(true);
        canvas.parentNode.replaceChild(fresh, canvas);
        const c = fresh;

        function onStart(e) {
            if (modo === 'texto') return;
            e.preventDefault();
            const pos = getPos(c, e);

            /* ── Modo seleccionar ── */
            if (modo === 'select') {
                // Primero comprobar handles de imagen ya seleccionada
                if (selectedImageIdx !== null && trazos[selectedImageIdx]) {
                    const hit = getImageHandleHit(pos.x, pos.y, trazos[selectedImageIdx]);
                    if (hit === 'delete') {
                        trazos.splice(selectedImageIdx, 1);
                        selectedImageIdx = null;
                        redrawCanvas();
                        programarAutoguardado();
                        return;
                    }
                    if (hit) {
                        const img = trazos[selectedImageIdx];
                        const opp = { TL:'BR', TR:'BL', BL:'TR', BR:'TL' };
                        const cornerKey = hit.replace('resize-', '');
                        const anchorWorld = hit.startsWith('resize-') ? getWorldCorner(img, opp[cornerKey]) : null;
                        imgInteraction = { type: hit, startX: pos.x, startY: pos.y, origImg: { x: img.x, y: img.y, w: img.w, h: img.h, rotation: img.rotation || 0 }, anchorWorld};
                        dibujando = true;
                        return;
                    }
                }
                // Buscar imagen bajo el cursor (de arriba a abajo)
                let found = false;
                for (let i = trazos.length - 1; i >= 0; i--) {
                    if (trazos[i].type !== 'image') continue;
                    const hit = getImageHandleHit(pos.x, pos.y, trazos[i]);
                    if (hit) {
                        selectedImageIdx = i;
                        const img = trazos[i];
                        const opp = { TL:'BR', TR:'BL', BL:'TR', BR:'TL' };
                        const cornerKey = hit.replace('resize-', '');
                        const anchorWorld = hit.startsWith('resize-') ? getWorldCorner(img, opp[cornerKey]) : null;
                        imgInteraction = { type: hit, startX: pos.x, startY: pos.y, origImg: { x: img.x, y: img.y, w: img.w, h: img.h, rotation: img.rotation || 0 }, anchorWorld};
                        dibujando = true;
                        redrawCanvas();
                        found = true;
                        break;
                    }
                }
                if (!found) { selectedImageIdx = null; redrawCanvas(); }
                return;
            }

            /* ── Modos dibujo ── */
            dibujando = true;
            const esborrador = modo === 'borrador';
            trazoActual = {
                color: esborrador ? '#fffef0' : colorActual,
                width: esborrador ? grosor * 4 : grosor,
                points: [pos],
            };
        }

        function onMove(e) {
            if (!dibujando) return;
            e.preventDefault();
            const pos = getPos(c, e);

            /* ── Modo seleccionar ── */
            if (modo === 'select' && imgInteraction && selectedImageIdx !== null) {
                const img = trazos[selectedImageIdx];
                const orig = imgInteraction.origImg;
                const dx = pos.x - imgInteraction.startX;
                const dy = pos.y - imgInteraction.startY;

                if (imgInteraction.type === 'move') {
                    img.x = orig.x + dx;
                    img.y = orig.y + dy;
                } else if (imgInteraction.type === 'rotate') {
                    const cx = orig.x + orig.w / 2, cy = orig.y + orig.h / 2;
                    img.rotation = Math.atan2(pos.x - cx, -(pos.y - cy));
                } else if (imgInteraction.type.startsWith('resize-')) {
                    const anchor = imgInteraction.anchorWorld;
                    const rot = orig.rotation || 0;
                    const cos = Math.cos(-rot), sin = Math.sin(-rot);
                    const mdx = pos.x - anchor.x, mdy = pos.y - anchor.y;
                    const mlx = cos * mdx - sin * mdy;
                    const mly = sin * mdx + cos * mdy;
                    const newW = Math.max(20, Math.abs(mlx));
                    const newH = Math.max(20, Math.abs(mly));
                    const cosFwd = Math.cos(rot), sinFwd = Math.sin(rot);
                    // Signo de la esquina arrastrada en espacio local
                    const corner = imgInteraction.type.replace('resize-', '');
                    const sx = (corner === 'TR' || corner === 'BR') ? 1 : -1;
                    const sy = (corner === 'BL' || corner === 'BR') ? 1 : -1;
                    // Nuevo centro = anchor + R*(sx*newW/2, sy*newH/2)
                    const newCx = anchor.x + cosFwd * (sx * newW / 2) - sinFwd * (sy * newH / 2);
                    const newCy = anchor.y + sinFwd * (sx * newW / 2) + cosFwd * (sy * newH / 2);
                    img.w = newW;
                    img.h = newH;
                    img.x = newCx - newW / 2;
                    img.y = newCy - newH / 2;
                    img.rotation = rot;
                }
                redrawCanvas();
                return;
            }

            /* ── Modos dibujo ── */
            if (!trazoActual) return;
            trazoActual.points.push(pos);
            const ctx = c.getContext('2d');
            const pts = trazoActual.points;
            ctx.beginPath();
            ctx.strokeStyle = trazoActual.color;
            ctx.lineWidth = trazoActual.width;
            ctx.lineCap = 'round';
            ctx.lineJoin = 'round';
            if (pts.length >= 2) {
                ctx.moveTo(pts[pts.length - 2].x, pts[pts.length - 2].y);
                ctx.lineTo(pts[pts.length - 1].x, pts[pts.length - 1].y);
                ctx.stroke();
            }
        }

        function onEnd() {
            if (!dibujando) return;
            dibujando = false;
            if (modo === 'select') {
                imgInteraction = null;
                programarAutoguardado();
                return;
            }
            if (trazoActual && trazoActual.points.length > 0) {
                trazos.push(trazoActual);
            }
            trazoActual = null;
            programarAutoguardado();
        }

        c.addEventListener('mousedown', onStart);
        c.addEventListener('mousemove', onMove);
        c.addEventListener('mouseup', onEnd);
        c.addEventListener('mouseleave', onEnd);
        c.addEventListener('touchstart', onStart, { passive: false });
        c.addEventListener('touchmove', onMove, { passive: false });
        c.addEventListener('touchend', onEnd);
    }

    /* ── Modo de herramienta ─────────────────────────────────────────────── */
    function setModo(m) {
        if (m !== 'select') { selectedImageIdx = null; redrawCanvas(); }
        modo = m;
        ['select', 'lapiz', 'texto', 'borrador'].forEach(t => {
            document.getElementById('nm-tool-' + t)?.classList.toggle('active', t === m);
        });
        const canvas = document.getElementById('nm-canvas');
        const textarea = document.getElementById('nm-textarea');
        if (m === 'texto') {
            canvas.style.pointerEvents = 'none';
            textarea.style.pointerEvents = 'auto';
            textarea.focus();
        } else {
            canvas.style.pointerEvents = 'auto';
            textarea.style.pointerEvents = 'none';
        }
        if (m === 'select') canvas.style.cursor = 'default';
        else canvas.style.cursor = '';
    }

    /* ── Autoguardado ────────────────────────────────────────────────────── */
    function programarAutoguardado() {
        if (guardadoPendiente) clearTimeout(guardadoPendiente);
        guardadoPendiente = setTimeout(guardarNotaActual, 1500);
    }

    async function guardarNotaActual() {
        if (!notaActual) return;
        const titulo = document.getElementById('nm-titulo-input').value.trim() || 'Nueva nota';
        const texto = document.getElementById('nm-textarea').value;
        const canvas_data = JSON.stringify(trazos);

        const body = { titulo, texto, canvas_data };
        try {
            const saved = await apiFetch('/' + notaActual.id, { method: 'PUT', body: JSON.stringify(body) });
            // actualizar en el array local
            const idx = notas.findIndex(n => n.id === notaActual.id);
            if (idx >= 0) notas[idx] = saved;
            notaActual = saved;
            trazos = JSON.parse(saved.canvas_data || '[]');
        } catch (err) {
            console.warn('Error guardando nota', err);
        }
    }

    /* ── Init general ────────────────────────────────────────────────────── */
    function init() {
        crearModalHTML();

        // Botón principal que abre el cuaderno
        document.getElementById('btn-notas')?.addEventListener('click', abrirModalNotas);

        // Cerrar modal
        document.getElementById('nm-btn-cerrar')?.addEventListener('click', cerrarModalNotas);
        document.getElementById('nm-overlay')?.addEventListener('click', e => {
            if (e.target === document.getElementById('nm-overlay')) cerrarModalNotas();
        });

        // Nueva nota
        document.getElementById('nm-btn-nueva')?.addEventListener('click', async () => {
            const nueva = await apiFetch('/', { method: 'POST', body: JSON.stringify({ titulo: 'Nueva nota' }) });
            notas.unshift(nueva);
            renderizarTablero();
            abrirEditor(nueva);
        });

        // Volver desde el editor
        document.getElementById('nm-btn-back')?.addEventListener('click', async () => {
            await guardarNotaActual();
            cerrarEditor();
            renderizarTablero();
        });

        // Guardar manual
        document.getElementById('nm-btn-save')?.addEventListener('click', async () => {
            await guardarNotaActual();
            const btn = document.getElementById('nm-btn-save');
            btn.textContent = 'Guardado!';
            setTimeout(() => { btn.textContent = 'Guardar'; }, 1200);
        });

        // Eliminar desde editor
        document.getElementById('nm-btn-delete')?.addEventListener('click', async () => {
            if (!notaActual || !confirm('Eliminar esta nota?')) return;
            await apiFetch('/' + notaActual.id, { method: 'DELETE' });
            notas = notas.filter(n => n.id !== notaActual.id);
            cerrarEditor();
            renderizarTablero();
        });

        // Herramientas
        document.getElementById('nm-tool-select')?.addEventListener('click', () => setModo('select'));
        document.getElementById('nm-tool-lapiz')?.addEventListener('click', () => setModo('lapiz'));
        document.getElementById('nm-tool-texto')?.addEventListener('click', () => setModo('texto'));
        document.getElementById('nm-tool-borrador')?.addEventListener('click', () => setModo('borrador'));

        document.getElementById('nm-color-picker')?.addEventListener('input', e => {
            colorActual = e.target.value;
        });

        document.getElementById('nm-grosor')?.addEventListener('change', e => {
            grosor = parseInt(e.target.value, 10);
        });

        document.getElementById('nm-tool-limpiar')?.addEventListener('click', () => {
            if (!confirm('Limpiar todo el dibujo?')) return;
            trazos = [];
            redrawCanvas();
            programarAutoguardado();
        });

        // Textarea autoguardado
        document.getElementById('nm-textarea')?.addEventListener('input', () => programarAutoguardado());
        document.getElementById('nm-titulo-input')?.addEventListener('input', () => programarAutoguardado());

        // Pegar imágenes desde portapapeles
        document.addEventListener('paste', e => {
            const editorVisible = document.getElementById('nm-editor-overlay')?.style.display !== 'none';
            if (!editorVisible) return;
            const items = e.clipboardData?.items;
            if (!items) return;
            for (const item of items) {
                if (!item.type.startsWith('image/')) continue;
                e.preventDefault();
                const blob = item.getAsFile();
                const reader = new FileReader();
                reader.onload = ev => {
                    const canvas = document.getElementById('nm-canvas');
                    const img = new Image();
                    img.onload = () => {
                        // Comprimir: máx 1200px ancho, JPEG 80% → reduce tamaño ~10x
                        const MAX_PX = 1200;
                        const scale = img.width > MAX_PX ? MAX_PX / img.width : 1;
                        const cw = Math.round(img.width * scale);
                        const ch = Math.round(img.height * scale);
                        const offscreen = document.createElement('canvas');
                        offscreen.width = cw;
                        offscreen.height = ch;
                        offscreen.getContext('2d').drawImage(img, 0, 0, cw, ch);
                        const compressedSrc = offscreen.toDataURL('image/jpeg', 0.8);

                        // Cachear imagen ya cargada para evitar parpadeo
                        const finalImg = new Image();
                        finalImg.onload = () => {
                            imgCache.set(compressedSrc, finalImg);
                            // Centrar en el canvas, máx 60% de ancho
                            const maxW = Math.min(cw, canvas.width * 0.6);
                            const s2 = maxW / cw;
                            const w = cw * s2, h = ch * s2;
                            const x = (canvas.width - w) / 2;
                            const y = (canvas.height - h) / 2;
                            const entry = { type: 'image', src: compressedSrc, x, y, w, h, rotation: 0 };
                            trazos.push(entry);
                            selectedImageIdx = trazos.length - 1;
                            setModo('select');
                            redrawCanvas();
                            programarAutoguardado();
                        };
                        finalImg.src = compressedSrc;
                    };
                    img.src = ev.target.result;
                };
                reader.readAsDataURL(blob);
                break;
            }
        });

        // Atajos de teclado (solo cuando el editor esta abierto)
        document.addEventListener('keydown', e => {
            const editorVisible = document.getElementById('nm-editor-overlay')?.style.display !== 'none';
            if (!editorVisible) return;
            const tag = document.activeElement?.tagName?.toLowerCase();
            if (tag === 'input' || tag === 'textarea') return;
            if ((e.key === 'Delete' || e.key === 'Backspace') && modo === 'select' && selectedImageIdx !== null) {
                trazos.splice(selectedImageIdx, 1);
                selectedImageIdx = null;
                redrawCanvas();
                programarAutoguardado();
                return;
            }
            if (e.key === 's' || e.key === 'S') setModo('select');
            if (e.key === 't' || e.key === 'T') setModo('texto');
            if (e.key === 'p' || e.key === 'P') setModo('lapiz');
            if (e.key === 'e' || e.key === 'E') setModo('borrador');
            if (e.key === 'Escape') {
                guardarNotaActual().then(() => { cerrarEditor(); renderizarTablero(); });
            }
        });
    }

    // Esperar a que el DOM esté listo
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
