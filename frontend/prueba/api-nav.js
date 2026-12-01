// Actualiza el botón de API en la nav según el plan del usuario
(async () => {
    const tab = document.getElementById('nav-api-tab');
    if (!tab) return;
    try {
        const user = await KS_AUTH.me();
        if (user && ['pro', 'enterprise'].includes(user.plan)) {
            tab.textContent = 'API';
        }
    } catch {}
})();
