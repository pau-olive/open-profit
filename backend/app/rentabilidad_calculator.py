import logging
from typing import Any

logger = logging.getLogger(__name__)


# Tiers de tarifa FBA de Amazon ES/EU (mismos que hazmat.js en el frontend)
_FBA_TIERS = [
    # (max_largo, max_ancho, max_alto, max_g, fee_fija, [(max_g, fee), ...])
    (20,  15,  1,    80,   2.70, []),
    (33,  23,  2.5,  460,  3.10, []),
    (33,  23,  5,    960,  3.46, []),
    (45,  34,  26,   11900, 4.50, [
        (400,   3.28), (500,  3.46), (700,  3.64), (900,  3.90),
        (1000,  4.00), (1200, 4.40), (1500, 4.75), (2000, 5.06),
        (3000,  5.89), (5000, 7.17), (7000, 8.23), (9000, 9.44),
        (11900, 10.80),
    ]),
    (61,  46,  46,   31500, 8.26, []),
    (120, 60,  60,   31500, 11.30, []),
    (float('inf'), float('inf'), float('inf'), float('inf'), 17.50, []),
]

_FBA_WEIGHT_ONLY = [
    (80,    2.70), (460,  3.10), (960,  3.46),
    (1000,  4.00), (1200, 4.40), (1500, 4.75), (2000, 5.06),
    (3000,  5.89), (5000, 7.17), (7000, 8.23), (9000, 9.44),
    (11900, 10.80),
]
_FBA_DEFAULT = 4.50


def calcular_fba_fee(
    peso_g: int | None,
    largo_cm: float | None,
    ancho_cm: float | None,
    alto_cm: float | None,
) -> float:
    """Calcula la tarifa de fulfillment FBA según tiers de Amazon ES/EU.

    Con dimensiones completas clasifica por tamaño + peso.
    Sin dimensiones clasifica solo por peso.
    Sin datos devuelve el valor por defecto de 4.50€.
    """
    g = peso_g or 0
    largo = largo_cm or 0.0
    ancho = ancho_cm or 0.0
    alto  = alto_cm  or 0.0

    if largo > 0 and ancho > 0 and alto > 0:
        d1, d2, d3 = sorted([largo, ancho, alto], reverse=True)
        for max_l, max_a, max_al, max_g, fee_fija, fee_tiers in _FBA_TIERS:
            if d1 <= max_l and d2 <= max_a and d3 <= max_al and g <= max_g:
                for tier_g, tier_fee in fee_tiers:
                    if g <= tier_g:
                        return tier_fee
                return fee_fija
        return 17.50

    if g > 0:
        for max_g, fee in _FBA_WEIGHT_ONLY:
            if g <= max_g:
                return fee

    return _FBA_DEFAULT


def calcular_rentabilidad(
    *,
    precio_amazon: float,
    precio_proveedor: float,
    envio_cliente: float = 0.0,
    costo_envio_fbm: float = 0.0,
    fba_fee_fijo: float = 0.0,
    tasa_amazon: float = 0.15,
    tarifa_plan_individual: float = 0.0,  # 0.0 = sin comisión; 1.0 = con comisión Amazon plan individual
    roi_minimo_pct: float = 10.0,
    beneficio_minimo: float = 1.0,
) -> dict[str, Any]:
    """Calcula rentabilidad FBM/FBA de forma determinista.

    Devuelve el formato esperado por `amazon_scraper.py`.

    Criterio de rentabilidad:
    - rentable en un método si ROI >= roi_minimo_pct (beneficio / precio_proveedor * 100)
      Y beneficio >= beneficio_minimo (mínimo 1€ absoluto).
    """
    precio_amazon = float(precio_amazon or 0.0)
    precio_proveedor = float(precio_proveedor or 0.0)
    envio_cliente = float(envio_cliente or 0.0)
    costo_envio_fbm = float(costo_envio_fbm or 0.0)
    fba_fee_fijo = float(fba_fee_fijo or 0.0)

    ingreso_total = precio_amazon + envio_cliente

    # Referral fee (Amazon) con mínimo
    referral_fee = max(0.30, ingreso_total * float(tasa_amazon))

    # FBM: tú pagas el envío
    amazon_fees_fbm = referral_fee + float(tarifa_plan_individual)
    beneficio_fbm = ingreso_total - amazon_fees_fbm - precio_proveedor - costo_envio_fbm
    margen_fbm = (beneficio_fbm / ingreso_total * 100.0) if ingreso_total > 0 else 0.0
    roi_fbm = (beneficio_fbm / precio_proveedor * 100.0) if precio_proveedor > 0 else 0.0

    # FBA: Amazon cobra fulfilment fee, tú no pagas envío (según tu modelo)
    amazon_fees_fba = referral_fee + float(tarifa_plan_individual) + fba_fee_fijo
    beneficio_fba = precio_amazon - amazon_fees_fba - precio_proveedor
    margen_fba = (beneficio_fba / precio_amazon * 100.0) if precio_amazon > 0 else 0.0
    roi_fba = (beneficio_fba / precio_proveedor * 100.0) if precio_proveedor > 0 else 0.0

    ok_fbm = roi_fbm >= float(roi_minimo_pct) and beneficio_fbm >= float(beneficio_minimo)
    ok_fba = roi_fba >= float(roi_minimo_pct) and beneficio_fba >= float(beneficio_minimo)

    if ok_fbm and ok_fba:
        rentable = "si"
        son_rentables = True
        razon = "OK (FBM y FBA rentables)"
    elif ok_fbm:
        rentable = "solo_fbm"
        son_rentables = True
        razon = "OK (solo FBM rentable)"
    elif ok_fba:
        rentable = "solo_fba"
        son_rentables = True
        razon = "OK (solo FBA rentable)"
    else:
        rentable = "no"
        son_rentables = False
        razon = f"No rentable (FBM roi={roi_fbm:.1f}% ben={beneficio_fbm:.2f}€ | FBA roi={roi_fba:.1f}% ben={beneficio_fba:.2f}€)"

    return {
        "son_rentables": son_rentables,
        "rentable": rentable,
        "razon_rechazo": None if son_rentables else razon,
        "beneficio_fbm": float(beneficio_fbm),
        "margen_fbm": float(margen_fbm),
        "roi_fbm": float(roi_fbm),
        "beneficio_fba": float(beneficio_fba),
        "margen_fba": float(margen_fba),
        "roi_fba": float(roi_fba),
    }


def log_rentabilidad(nombre: str, precio_amazon: float, precio_proveedor: float, resultado: dict[str, Any]) -> None:
    """Log breve para depuración. No lanza excepciones."""
    try:
        logger.info(
            "RENTABILIDAD | %s | Amazon=%.2f€ | Prov=%.2f€ | FBM roi=%.1f%% (%.2f€) | FBA roi=%.1f%% (%.2f€) | rentable=%s",
            (nombre or "-")[:80],
            float(precio_amazon or 0),
            float(precio_proveedor or 0),
            float(resultado.get("roi_fbm", 0.0) or 0.0),
            float(resultado.get("beneficio_fbm", 0.0) or 0.0),
            float(resultado.get("roi_fba", 0.0) or 0.0),
            float(resultado.get("beneficio_fba", 0.0) or 0.0),
            resultado.get("rentable", "no"),
        )
    except Exception:
        return
