// facturacion.js - Gestión de facturas de suscripción para clientes

(() => {
    function qs(id) {
        return document.getElementById(id);
    }

    function safeText(v) {
        return String(v ?? '').replace(/[<>]/g, '').trim();
    }

    function escapeHtml(str) {
        return String(str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    function formatDate(dateStr) {
        if (!dateStr) return '-';
        const d = new Date(dateStr);
        if (Number.isNaN(d.getTime())) return safeText(dateStr);
        return d.toLocaleDateString();
    }

    const _KS_RATES_F = { uk: 1/1.17, pl: 1/0.233, se: 1/0.088, tr: 1/0.027 };
    const _KS_SYM_F   = { uk:'£', pl:'zł', se:'kr', tr:'₺', default:'€' };
    const _KS_DEC_F   = { se:0, tr:0 };
    function fmtFacAmt(v) {
        const k = window._ksUserCurrKey || 'default';
        const rate = _KS_RATES_F[k];
        const val  = rate ? (Number(v) || 0) * rate : (Number(v) || 0);
        const sym  = _KS_SYM_F[k] || '€';
        const dec  = _KS_DEC_F[k] ?? 2;
        return `${sym}${val.toFixed(dec)}`;
    }

    async function loadInvoices() {
        const api = window.KS_AUTH;
        const tbody = qs('ks-invoice-tbody');
        if (!api || !tbody) return;

        try {
            // Intentar cargar facturas reales del backend
            const res = await api.authFetch(`${BACKEND_URL}/billing/subscription-invoices`);
            if (!res.ok) {
                // Manejar graceful degradation si el endpoint no existe aún
                if (res.status === 404) {
                    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;padding:2rem;color:#6b7280;">Todavía no hay facturas disponibles.</td></tr>`;
                    return;
                }
                throw new Error('Error al cargar facturas');
            }

            const items = await res.json();
            
            if (!Array.isArray(items) || items.length === 0) {
                tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;padding:2rem;color:#6b7280;">No se han encontrado facturas.</td></tr>`;
                return;
            }

            tbody.innerHTML = items.map(inv => {
                const url = inv.pdf_url || '#';
                return `
                    <tr>
                        <td>${formatDate(inv.date)}</td>
                        <td>${safeText(inv.invoice_number)}</td>
                        <td>${safeText(inv.description)}</td>
                        <td>${fmtFacAmt(inv.amount)}</td>
                        <td><span class="ks-status-paid">Pagado</span></td>
                        <td>
                            <button class="ks-btn-download ks-download-invoice" data-id="${safeText(inv.id)}" type="button">Descargar PDF</button>
                        </td>
                    </tr>
                `;
            }).join('');

            // Event listener para descargar
            tbody.querySelectorAll('.ks-download-invoice').forEach(btn => {
                btn.addEventListener('click', async () => {
                    const id = btn.getAttribute('data-id');
                    try {
                        const res = await api.authFetch(`${BACKEND_URL}/billing/subscription-invoices/${id}/pdf`);
                        if (!res.ok) throw new Error('Error descargando PDF');
                        const blob = await res.blob();
                        const blobUrl = URL.createObjectURL(blob);
                        const a = document.createElement('a');
                        a.href = blobUrl;
                        a.download = `factura-${id}.pdf`;
                        document.body.appendChild(a);
                        a.click();
                        setTimeout(() => { URL.revokeObjectURL(blobUrl); a.remove(); }, 1000);
                    } catch (e) {
                        alert('No se pudo descargar la factura. ' + e.message);
                    }
                });
            });

        } catch (e) {
            tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;padding:2rem;color:#dc2626;">Error cargando facturas. Si el problema persiste, contacte con soporte.</td></tr>`;
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        loadInvoices();
    });
})();
