// calculadora.js - Calculadora flotante rápida

(() => {
    'use strict';

    /* ── Crear estructura HTML ─────────────────────────────────────────────── */
    function crearCalculadoraHTML() {
        const wrap = document.createElement('div');
        wrap.id = 'calc-modal';
        wrap.innerHTML = `
<div class="calc-overlay" id="calc-overlay">
  <div class="calc-panel" id="calc-panel">
    <div class="calc-header">
      <span class="calc-title">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align:-3px;margin-right:6px"><rect x="4" y="2" width="16" height="20" rx="2"/><line x1="8" y1="6" x2="16" y2="6"/><line x1="8" y1="10" x2="10" y2="10"/><line x1="14" y1="10" x2="16" y2="10"/><line x1="8" y1="14" x2="10" y2="14"/><line x1="14" y1="14" x2="16" y2="14"/><line x1="8" y1="18" x2="10" y2="18"/><line x1="14" y1="18" x2="16" y2="18"/></svg>Calculadora
      </span>
      <button class="calc-btn-close" id="calc-btn-cerrar" title="Cerrar">&times;</button>
    </div>
    <div class="calc-display-wrap">
      <div class="calc-expr" id="calc-expr">&nbsp;</div>
      <input class="calc-display" id="calc-display" value="0" readonly>
    </div>
    <div class="calc-grid">
      <button class="calc-key calc-key-fn" data-action="clear">AC</button>
      <button class="calc-key calc-key-fn" data-action="sign">+/−</button>
      <button class="calc-key calc-key-fn" data-action="percent">%</button>
      <button class="calc-key calc-key-op" data-action="op" data-op="/">÷</button>

      <button class="calc-key" data-digit="7">7</button>
      <button class="calc-key" data-digit="8">8</button>
      <button class="calc-key" data-digit="9">9</button>
      <button class="calc-key calc-key-op" data-action="op" data-op="*">×</button>

      <button class="calc-key" data-digit="4">4</button>
      <button class="calc-key" data-digit="5">5</button>
      <button class="calc-key" data-digit="6">6</button>
      <button class="calc-key calc-key-op" data-action="op" data-op="-">−</button>

      <button class="calc-key" data-digit="1">1</button>
      <button class="calc-key" data-digit="2">2</button>
      <button class="calc-key" data-digit="3">3</button>
      <button class="calc-key calc-key-op calc-key-op-tall" data-action="op" data-op="+">+</button>

      <button class="calc-key calc-key-zero" data-digit="0">0</button>
      <button class="calc-key" data-action="dot">.</button>
      <button class="calc-key calc-key-equal" data-action="equal">=</button>
    </div>
  </div>
</div>`;
        document.body.appendChild(wrap);
    }

    /* ── Estado ────────────────────────────────────────────────────────────── */
    let currentVal = '0';
    let prevVal = null;
    let pendingOp = null;
    let waitingNewVal = false;
    let exprStr = '';

    /* ── Helpers display ───────────────────────────────────────────────────── */
    function updateDisplay() {
        const el = document.getElementById('calc-display');
        if (!el) return;
        const num = parseFloat(currentVal);
        if (isNaN(num)) { el.value = 'Error'; return; }
        const str = Number.isInteger(num) && !currentVal.endsWith('.')
            ? num.toLocaleString('es-ES')
            : currentVal.replace('.', ',');
        el.value = str;
    }

    function setExpr(txt) {
        const el = document.getElementById('calc-expr');
        if (el) el.innerHTML = txt || '&nbsp;';
    }

    function opSymbol(op) {
        return { '+': '+', '-': '−', '*': '×', '/': '÷' }[op] || op;
    }

    /* ── Lógica ─────────────────────────────────────────────────────────────── */
    function applyOp(a, op, b) {
        a = parseFloat(a); b = parseFloat(b);
        switch (op) {
            case '+': return a + b;
            case '-': return a - b;
            case '*': return a * b;
            case '/': return b !== 0 ? a / b : NaN;
        }
        return b;
    }

    function handleDigit(d) {
        if (waitingNewVal) { currentVal = d; waitingNewVal = false; }
        else if (currentVal === '0') currentVal = d;
        else if (currentVal.length < 15) currentVal += d;
        updateDisplay();
    }

    function handleDot() {
        if (waitingNewVal) { currentVal = '0.'; waitingNewVal = false; }
        else if (!currentVal.includes('.')) currentVal += '.';
        updateDisplay();
    }

    function handleOp(op) {
        if (pendingOp && !waitingNewVal) {
            const result = applyOp(prevVal, pendingOp, currentVal);
            exprStr = formatNum(result) + ' ' + opSymbol(op) + ' ';
            currentVal = isNaN(result) ? '0' : String(result);
            prevVal = currentVal;
        } else {
            prevVal = currentVal;
            exprStr = formatNum(currentVal) + ' ' + opSymbol(op) + ' ';
        }
        pendingOp = op;
        waitingNewVal = true;
        setExpr(exprStr);
        updateDisplay();
        highlightOp(op);
    }

    function handleEqual() {
        if (!pendingOp) return;
        const a = parseFloat(prevVal), b = parseFloat(currentVal);
        const result = applyOp(a, pendingOp, b);
        setExpr(formatNum(a) + ' ' + opSymbol(pendingOp) + ' ' + formatNum(b) + ' =');
        currentVal = isNaN(result) ? 'Error' : String(parseFloat(result.toPrecision(12)));
        prevVal = null; pendingOp = null; waitingNewVal = true;
        updateDisplay();
        highlightOp(null);
    }

    function handleClear() {
        currentVal = '0'; prevVal = null; pendingOp = null; waitingNewVal = false; exprStr = '';
        setExpr('');
        updateDisplay();
        highlightOp(null);
    }

    function handleSign() {
        currentVal = String(parseFloat(currentVal) * -1);
        updateDisplay();
    }

    function handlePercent() {
        currentVal = String(parseFloat(currentVal) / 100);
        updateDisplay();
    }

    function formatNum(n) {
        const num = parseFloat(n);
        if (isNaN(num)) return n;
        return Number.isInteger(num) ? String(num) : parseFloat(num.toPrecision(10)).toString();
    }

    function highlightOp(op) {
        document.querySelectorAll('#calc-modal .calc-key-op').forEach(btn => {
            btn.classList.toggle('calc-key-op-active', btn.dataset.op === op);
        });
    }

    /* ── Abrir / cerrar ─────────────────────────────────────────────────────── */
    function abrirCalculadora() {
        const modal = document.getElementById('calc-modal');
        const overlay = document.getElementById('calc-overlay');
        if (modal) modal.style.display = 'block';
        if (overlay) overlay.style.display = 'flex';
    }

    function cerrarCalculadora() {
        const modal = document.getElementById('calc-modal');
        const overlay = document.getElementById('calc-overlay');
        if (overlay) overlay.style.display = 'none';
        if (modal) modal.style.display = 'none';
    }

    /* ── Init ───────────────────────────────────────────────────────────────── */
    function init() {
        crearCalculadoraHTML();

        document.getElementById('btn-calculadora')?.addEventListener('click', abrirCalculadora);
        document.getElementById('calc-btn-cerrar')?.addEventListener('click', cerrarCalculadora);
        document.getElementById('calc-overlay')?.addEventListener('click', e => {
            if (e.target === document.getElementById('calc-overlay')) cerrarCalculadora();
        });

        const panel = document.getElementById('calc-panel');
        if (panel) {
            panel.addEventListener('click', e => {
                const btn = e.target.closest('button[data-digit], button[data-action]');
                if (!btn) return;
                if (btn.dataset.digit !== undefined) handleDigit(btn.dataset.digit);
                else if (btn.dataset.action === 'op') handleOp(btn.dataset.op);
                else if (btn.dataset.action === 'equal') handleEqual();
                else if (btn.dataset.action === 'clear') handleClear();
                else if (btn.dataset.action === 'sign') handleSign();
                else if (btn.dataset.action === 'percent') handlePercent();
                else if (btn.dataset.action === 'dot') handleDot();
            });
        }

        document.addEventListener('keydown', e => {
            if (document.getElementById('calc-overlay')?.style.display === 'none') return;
            if (e.key === 'Escape') { cerrarCalculadora(); return; }
            const tag = document.activeElement?.tagName?.toLowerCase();
            if (tag === 'input' || tag === 'textarea') return;
            if (e.key >= '0' && e.key <= '9') handleDigit(e.key);
            else if (e.key === '.') handleDot();
            else if (e.key === '+') handleOp('+');
            else if (e.key === '-') handleOp('-');
            else if (e.key === '*') handleOp('*');
            else if (e.key === '/') { e.preventDefault(); handleOp('/'); }
            else if (e.key === 'Enter' || e.key === '=') handleEqual();
            else if (e.key === 'Backspace') {
                if (currentVal.length > 1) currentVal = currentVal.slice(0, -1);
                else currentVal = '0';
                updateDisplay();
            }
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
