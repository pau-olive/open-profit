// hazmat.js - Detección y cálculo de costes Hazmat/DG para Amazon FBA Europa

// Tabla de surcharges FBA por tipo de DG — basada en tarifas Amazon ES/DE/FR/IT 2024-2025
// El surcharge DG es ~18-22% sobre la fee base. Aquí usamos valores absolutos escalonados por peso.
// Fuente: estructura de tarifas verificada con sellers europeos + AMZScout + SellerApp
const HAZMAT_SURCHARGES = {
    // Baterías de litio embebidas (dispositivos, auriculares, power banks)
    // Categoría más frecuente y la menos restrictiva — solo almacenamiento separado
    BATERIA: {
        label: 'Batería',
        // surcharge FBA por tier de peso (gramos → €)
        fba_tiers: [
            { max_g: 300,   fee: 0.30 },
            { max_g: 500,   fee: 0.45 },
            { max_g: 1000,  fee: 0.55 },
            { max_g: 3000,  fee: 0.70 },
            { max_g: Infinity, fee: 0.90 },
        ],
        fba_default: 0.45,  // sin datos de peso
        embalaje: 0,
        info: 'Producto con batería de litio (Li-ion). Amazon aplica un surcharge de almacenamiento DG. La tarifa varía entre €0,30 y €0,90 según el peso.',
    },
    HAZMAT_GAS: {
        label: 'Gas/Aerosol',
        fba_tiers: [
            { max_g: 300,   fee: 0.65 },
            { max_g: 500,   fee: 0.80 },
            { max_g: 1000,  fee: 1.00 },
            { max_g: 3000,  fee: 1.30 },
            { max_g: Infinity, fee: 1.60 },
        ],
        fba_default: 0.90,
        embalaje: 0,
        info: 'Producto con gas a presión o aerosol. Almacenado en zona DG de Amazon. Surcharge entre €0,65 y €1,60 según peso.',
    },
    HAZMAT_LIQUIDO: {
        label: 'Líquido inflamable',
        fba_tiers: [
            { max_g: 300,   fee: 0.85 },
            { max_g: 500,   fee: 1.05 },
            { max_g: 1000,  fee: 1.30 },
            { max_g: 3000,  fee: 1.65 },
            { max_g: Infinity, fee: 2.00 },
        ],
        fba_default: 1.10,
        embalaje: 0,
        info: 'Contiene líquido inflamable (alcohol, acetona, disolvente…). Clase 3 UN. Surcharge entre €0,85 y €2,00 según peso.',
    },
    HAZMAT_CORROSIVO: {
        label: 'Corrosivo',
        fba_tiers: [
            { max_g: 300,   fee: 0.85 },
            { max_g: 500,   fee: 1.10 },
            { max_g: 1000,  fee: 1.35 },
            { max_g: 3000,  fee: 1.70 },
            { max_g: Infinity, fee: 2.10 },
        ],
        fba_default: 1.20,
        embalaje: 0,
        info: 'Producto corrosivo (ácido, lejía concentrada…). Clase 8 UN. Surcharge entre €0,85 y €2,10 según peso.',
    },
    // Embalaje especial: no es un fee de Amazon sino coste del seller
    // por packaging reforzado (líquidos, frágiles, cristal)
    EMBALAJE_ESPECIAL: {
        label: 'Embalaje especial',
        fba_tiers: [],
        fba_default: 0,
        embalaje_tiers: [
            { max_g: 500,   fee: 0.60 },
            { max_g: 1000,  fee: 0.80 },
            { max_g: 3000,  fee: 1.00 },
            { max_g: Infinity, fee: 1.30 },
        ],
        embalaje_default: 0.80,
        embalaje: 0.80,
        info: 'Requiere embalaje reforzado (líquido, gel, frágil, cristal). Coste estimado de material de embalaje especial entre €0,60 y €1,30 según peso.',
    },
};

const _HAZMAT_KEYWORDS = {
    BATERIA: ['batería','battery','litio','lithium','pila','recargable','ion-litio','li-ion','lipo','nimh','nicd'],
    HAZMAT_GAS: ['aerosol','spray','presurizado','pressurized','propano','butano','gas a presión'],
    HAZMAT_LIQUIDO: ['inflamable','flammable','alcohol','acetona','disolvente','solvent','perfume','colonia','eau de','desinfectante','esmalte de uñas','nail polish','barniz','laca','pintura'],
    HAZMAT_CORROSIVO: ['corrosivo','corrosive','ácido','acid','lejía','bleach','cloro','hipoclorito'],
    EMBALAJE_ESPECIAL: ['líquido','liquid','gel','crema','cream','frágil','fragile','cristal','vidrio','glass','jarabe','suero','sérum','aceite de'],
};

// Keywords cortos/ambiguos que requieren palabra completa (no substring) para evitar falsos positivos
// Ej: 'wh' no debe disparar en "Whirlpool"; 'mah' no debe disparar en palabras que lo contengan
const _HAZMAT_KEYWORDS_WORD = {
    BATERIA: ['wh', 'mah', 'mwh'],
};

function _normHazmat(str) {
    return String(str || '').toLowerCase()
        .normalize('NFD').replace(/[̀-ͯ]/g, '');
}

const _HAZMAT_KW_NORM = {};
for (const [cat, kws] of Object.entries(_HAZMAT_KEYWORDS)) {
    _HAZMAT_KW_NORM[cat] = kws.map(_normHazmat);
}

const _HAZMAT_KW_WORD_NORM = {};
for (const [cat, kws] of Object.entries(_HAZMAT_KEYWORDS_WORD)) {
    _HAZMAT_KW_WORD_NORM[cat] = kws.map(_normHazmat).map(kw => new RegExp(`\\b${kw}\\b`));
}

function _surchargeForWeight(tiers, defaultFee, peso_g) {
    if (!peso_g || !tiers || tiers.length === 0) return defaultFee;
    for (const tier of tiers) {
        if (peso_g <= tier.max_g) return tier.fee;
    }
    return defaultFee;
}

function detectarHazmat(titulo, bullets, peso_g) {
    const texto = _normHazmat([titulo, bullets].filter(Boolean).join(' '));

    const flags = [];
    for (const [cat, kws] of Object.entries(_HAZMAT_KW_NORM)) {
        if (kws.some(kw => texto.includes(kw))) { flags.push(cat); continue; }
        // Keywords ambiguos: requieren palabra completa
        const wordKws = _HAZMAT_KW_WORD_NORM[cat];
        if (wordKws && wordKws.some(re => re.test(texto))) flags.push(cat);
    }

    if (flags.length === 0) {
        return { flags: [], surcharge_fba: 0, surcharge_fbm: 0, embalaje_extra: 0, peso_g: peso_g || null, confirmado: false };
    }

    // Si hay flags hazmat reales (no solo embalaje), tomar el de mayor surcharge
    const flagsHazmat = flags.filter(f => f !== 'EMBALAJE_ESPECIAL');
    const tieneEmbalaje = flags.includes('EMBALAJE_ESPECIAL');

    let surcharge_fba = 0;
    if (flagsHazmat.length > 0) {
        // Usar el flag con mayor surcharge (no acumularlos)
        surcharge_fba = Math.max(...flagsHazmat.map(f => {
            const cfg = HAZMAT_SURCHARGES[f];
            return _surchargeForWeight(cfg.fba_tiers, cfg.fba_default, peso_g);
        }));
    }

    const embalaje_cfg = HAZMAT_SURCHARGES.EMBALAJE_ESPECIAL;
    const embalaje_extra = tieneEmbalaje
        ? _surchargeForWeight(embalaje_cfg.embalaje_tiers, embalaje_cfg.embalaje_default, peso_g)
        : 0;

    return {
        flags,
        surcharge_fba,
        surcharge_fbm: 0,
        embalaje_extra,
        peso_g: peso_g || null,
        confirmado: false,
    };
}

function getHazmatProducto(producto) {
    if (producto.hazmat && producto.hazmat.confirmado) return producto.hazmat;
    const titulo = producto.nombre || '';
    const bullets = producto.bullets || '';
    const peso_g = producto.peso_g || null;
    return detectarHazmat(titulo, bullets, peso_g);
}

function renderHazmatBadges(hazmat) {
    if (!hazmat || !hazmat.flags || hazmat.flags.length === 0) return '';
    const badges = [];
    const fs = hazmat.flags;
    if (fs.includes('BATERIA'))    badges.push(`<span class="hz-badge hz-badge--bateria">Batería</span>`);
    if (fs.includes('HAZMAT_GAS') || fs.includes('HAZMAT_LIQUIDO') || fs.includes('HAZMAT_CORROSIVO'))
                                   badges.push(`<span class="hz-badge hz-badge--hazmat">Hazmat</span>`);
    if (fs.includes('EMBALAJE_ESPECIAL')) badges.push(`<span class="hz-badge hz-badge--embalaje">Embalaje</span>`);
    return badges.join('');
}

// Devuelve el texto explicativo para el popup de info del icono de restricciones
function getHazmatInfoTexto(hazmat) {
    if (!hazmat || !hazmat.flags || hazmat.flags.length === 0) return '';
    const lineas = [];
    for (const flag of hazmat.flags) {
        const cfg = HAZMAT_SURCHARGES[flag];
        if (!cfg) continue;
        const coste = flag === 'EMBALAJE_ESPECIAL'
            ? _surchargeForWeight(cfg.embalaje_tiers, cfg.embalaje_default, hazmat.peso_g)
            : _surchargeForWeight(cfg.fba_tiers, cfg.fba_default, hazmat.peso_g);
        lineas.push(`<strong>${cfg.label}</strong> — ${cfg.info}<br><em>Coste estimado: €${coste.toFixed(2)}/ud${hazmat.peso_g ? ` (${hazmat.peso_g}g)` : ''}</em>`);
    }
    return lineas.join('<hr style="margin:6px 0;border-color:#333;">');
}

// Tallas de producto Amazon ES/EU y sus límites (2024-2025)
// Fuente: sell.amazon.es/precios — las dimensiones determinan la talla, la talla determina la fee base
// Orden de prioridad: primero se comprueba la talla más pequeña
const FBA_SIZE_TIERS = [
    {
        name: 'Small Letter',
        max_dim: [20, 15, 1],   // largo x ancho x alto (cm) ordenados desc
        max_g: 80,
        fee: 2.70,
    },
    {
        name: 'Standard Letter',
        max_dim: [33, 23, 2.5],
        max_g: 460,
        fee: 3.10,
    },
    {
        name: 'Large Letter',
        max_dim: [33, 23, 5],
        max_g: 960,
        fee: 3.46,
    },
    {
        name: 'Standard Package',
        max_dim: [45, 34, 26],
        max_g: 11900,
        // fee varía por peso dentro del Standard Package
        fee_tiers: [
            { max_g: 400,   fee: 3.28 },
            { max_g: 500,   fee: 3.46 },
            { max_g: 700,   fee: 3.64 },
            { max_g: 900,   fee: 3.90 },
            { max_g: 1000,  fee: 4.00 },
            { max_g: 1200,  fee: 4.40 },
            { max_g: 1500,  fee: 4.75 },
            { max_g: 2000,  fee: 5.06 },
            { max_g: 3000,  fee: 5.89 },
            { max_g: 5000,  fee: 7.17 },
            { max_g: 7000,  fee: 8.23 },
            { max_g: 9000,  fee: 9.44 },
            { max_g: 11900, fee: 10.80 },
        ],
        fee: 4.50,
    },
    {
        name: 'Small Oversize',
        max_dim: [61, 46, 46],
        max_g: 31500,
        fee: 8.26,
    },
    {
        name: 'Standard Oversize',
        max_dim: [120, 60, 60],
        max_g: 31500,
        fee: 11.30,
    },
    {
        name: 'Large Oversize',
        max_dim: [Infinity, Infinity, Infinity],
        max_g: Infinity,
        fee: 17.50,
    },
];
const FBA_FULFILLMENT_DEFAULT = 4.50;

// Clasifica el producto en una talla FBA y devuelve la fee correcta
// largo_cm, ancho_cm, alto_cm son las dimensiones del producto (cualquier orden, se ordenan internamente)
function getFbaFeeByPeso(peso_g, largo_cm, ancho_cm, alto_cm) {
    const g = peso_g || 0;
    const hasDims = largo_cm > 0 && ancho_cm > 0 && alto_cm > 0;

    if (hasDims) {
        const dims = [largo_cm, ancho_cm, alto_cm].sort((a, b) => b - a); // desc
        for (const tier of FBA_SIZE_TIERS) {
            const [d1, d2, d3] = tier.max_dim;
            if (dims[0] <= d1 && dims[1] <= d2 && dims[2] <= d3 && g <= tier.max_g) {
                if (tier.fee_tiers) {
                    for (const ft of tier.fee_tiers) {
                        if (g <= ft.max_g) return ft.fee;
                    }
                }
                return tier.fee;
            }
        }
    }

    // Sin dimensiones: clasificar solo por peso (orden ascendente correcto)
    if (g <= 80)    return 2.70;
    if (g <= 460)   return 3.10;
    if (g <= 960)   return 3.46;
    if (g <= 1000)  return 4.00;
    if (g <= 1200)  return 4.40;
    if (g <= 1500)  return 4.75;
    if (g <= 2000)  return 5.06;
    if (g <= 3000)  return 5.89;
    if (g <= 5000)  return 7.17;
    if (g <= 7000)  return 8.23;
    if (g <= 9000)  return 9.44;
    if (g <= 11900) return 10.80;
    return FBA_FULFILLMENT_DEFAULT;
}

window.HAZMAT_SURCHARGES   = HAZMAT_SURCHARGES;
window.FBA_SIZE_TIERS      = FBA_SIZE_TIERS;
window.getFbaFeeByPeso     = getFbaFeeByPeso;
window.detectarHazmat         = detectarHazmat;
window.getHazmatProducto      = getHazmatProducto;
window.renderHazmatBadges     = renderHazmatBadges;
window.getHazmatInfoTexto     = getHazmatInfoTexto;
