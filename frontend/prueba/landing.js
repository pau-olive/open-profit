document.addEventListener('DOMContentLoaded', () => {
    const revealElements = document.querySelectorAll('.reveal');
    const revealOptions = { threshold: 0.15, rootMargin: "0px 0px -50px 0px" };
    const revealOnScroll = new IntersectionObserver(function(entries, observer) {
        entries.forEach(entry => {
            if (!entry.isIntersecting) return;
            entry.target.classList.add('active');
            observer.unobserve(entry.target);
        });
    }, revealOptions);
    revealElements.forEach(el => revealOnScroll.observe(el));

    const form = document.getElementById('contactForm');
    const statusMsg = document.getElementById('contactStatus');

    if(form) {
        form.addEventListener('submit', async (e) => {
            e.preventDefault();
            
            const name = document.getElementById('contactName').value;
            const email = document.getElementById('contactEmail').value;
            const phone = document.getElementById('contactPhone').value;
            const message = document.getElementById('contactMessage').value;

            const submitBtn = form.querySelector('.submit-btn');
            const originalText = submitBtn.textContent;
            submitBtn.textContent = 'Enviando...';
            submitBtn.disabled = true;

            try {
                const response = await fetch('/api/contact', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name, email, phone, message })
                });

                if (!response.ok) throw new Error('Error en el servidor');

                statusMsg.textContent = '¡Mensaje enviado con éxito! Nos pondremos en contacto pronto.';
                statusMsg.className = 'status-msg success';
                form.reset();
            } catch (err) {
                console.error(err);
                statusMsg.textContent = 'Hubo un error al enviar. Por favor, intenta nuevamente.';
                statusMsg.className = 'status-msg error';
            } finally {
                submitBtn.textContent = originalText;
                submitBtn.disabled = false;
                setTimeout(() => { statusMsg.className = 'status-msg hidden'; }, 5000);
            }
        });
    }
});

// ── NAV DROPDOWN ──────────────────────────────────────────────
function toggleNavDD() {
  var wrap = document.getElementById('dd-tools');
  if (!wrap) return;
  var open = wrap.classList.toggle('open');
}
document.addEventListener('click', function(e) {
  if (!e.target.closest || !e.target.closest('.nav-dropdown')) {
    var wrap = document.getElementById('dd-tools');
    if (wrap) wrap.classList.remove('open');
  }
});
