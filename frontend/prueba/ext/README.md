# Open Profit — control remoto de la extensión

La extensión (v1.2.0+) lee **`https://open-profit.com/ext/config.json`** en cada carga
(el service worker lo cachea 10 min). Editar ese fichero cambia la extensión de **todos
los usuarios** sin que reinstalen nada.

Ubicación en el servidor: `./frontend/prueba/ext/config.json`
(se sirve con `Cache-Control: no-cache`, así que el cambio se ve al momento al recargar).

## Qué puedo cambiar en caliente (sin reinstalar)

| Clave | Efecto |
|---|---|
| `enabled: false` | **Apaga** el overlay para todos (kill-switch). |
| `notice` | Muestra un banner dentro del overlay. `notice_level: "info"` (verde) o `"warn"` (ámbar). |
| `theme.*` | Cambia los colores del overlay (cabecera, acento, fondo, texto, bordes, radio). |
| `labels.*` | Cambia textos: `brand`, `providers`, `viewAmazon`, `notFound`, `loading`. |
| `min_version` | Si es mayor que la versión instalada, la extensión muestra "Nueva versión disponible" enlazando a `update_url`. |

Ejemplo — modo "mantenimiento":
```json
{ "enabled": true, "notice": "Estamos actualizando los precios, vuelve en un rato.", "notice_level": "warn", ... }
```

Ejemplo — cambiar el acento a azul:
```json
"theme": { "headerFrom": "#1e3a8a", "headerTo": "#2563eb", "accent": "#2563eb", "accentDark": "#1d4ed8", "accentSoft": "#eff6ff", "border": "#bfdbfe", ... }
```

## Qué NO se puede cambiar en caliente (requiere re-empaquetar el .zip)

- Permisos / `host_permissions` / nuevas webs de proveedores en el `manifest.json`.
- Cambios en la **lógica** JS (content.js / background.js / popup.js).

Para esos: editar `frontend/chrome-extension/`, **subir `min_version`** en `manifest.json` y en
`config.json`, regenerar `frontend/prueba/open-profit-extension.zip`. Los usuarios verán el
banner de actualización y se la bajan de nuevo.
