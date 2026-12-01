// admin_billing_tab.js - Gestión de datos de facturación (Empresa) en el panel de administrador

(() => {
    function qs(id) {
        return document.getElementById(id);
    }

    async function loadBillingSettings() {
        const api = window.KS_AUTH;
        if (!api) return;

        try {
            const res = await api.authFetch(`${BACKEND_URL}/admin/billing/company-settings`);
            if (res.ok) {
                const data = await res.json();
                if (qs('ks-billing-company')) qs('ks-billing-company').value = data.company_name || '';
                if (qs('ks-billing-nif')) qs('ks-billing-nif').value = data.nif || '';
                if (qs('ks-billing-address')) qs('ks-billing-address').value = data.address || '';
                if (qs('ks-billing-zip')) qs('ks-billing-zip').value = data.zip_code || '';
                if (qs('ks-billing-city')) qs('ks-billing-city').value = data.city || '';
                if (qs('ks-billing-country')) qs('ks-billing-country').value = data.country || 'España';
                if (qs('ks-billing-contact')) qs('ks-billing-contact').value = data.email || '';
            }
        } catch (e) {
            console.warn('No se pudo cargar la configuración de facturación de la empresa', e);
        }
    }

    async function saveBillingSettings() {
        const api = window.KS_AUTH;
        if (!api) return;

        const payload = {
            company_name: qs('ks-billing-company')?.value.trim() || '',
            nif: qs('ks-billing-nif')?.value.trim() || '',
            address: qs('ks-billing-address')?.value.trim() || '',
            zip_code: qs('ks-billing-zip')?.value.trim() || '',
            city: qs('ks-billing-city')?.value.trim() || '',
            country: qs('ks-billing-country')?.value.trim() || '',
            email: qs('ks-billing-contact')?.value.trim() || ''
        };

        try {
            const res = await api.authFetch(`${BACKEND_URL}/admin/billing/company-settings`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            if (!res.ok) {
                alert('Hubo un error al guardar los datos de facturación. ¿Están configurados los endpoints en el backend?');
                return;
            }
            alert('Datos de facturación de la empresa guardados correctamente.');
        } catch (e) {
            alert('Error de red al guardar configuración: ' + e.message);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        // Observar cuando se crea el DOM (aunque en settings ya está ahí, o se inserta si es un SPA)
        // Insertaremos el botón de guardar en el html de forma dinámica para no tener que reemplazar todo el bloque HTML otra vez
        const card = qs('ks-billing-company')?.closest('.advanced-card');
        if (card) {
            const btnWrap = document.createElement('div');
            btnWrap.className = 'advanced-row';
            btnWrap.style.marginTop = '1rem';
            
            const saveBtn = document.createElement('button');
            saveBtn.className = 'btn btn-success';
            saveBtn.textContent = 'Guardar Datos de Facturación';
            saveBtn.type = 'button';
            saveBtn.onclick = saveBillingSettings;

            btnWrap.appendChild(saveBtn);
            card.appendChild(btnWrap);
        }

        // Cargar los ajustes iniciales si el backend está listo
        loadBillingSettings();
    });
})();