"""Pruebas de la lógica de negocio pura (sin base de datos ni red).

Ejecutar desde backend/:  python -m pytest -q
"""
import pytest

from app.amazon_url_utils import extract_asin, get_amazon_domain, normalize_amazon_url
from app.rentabilidad_calculator import calcular_fba_fee, calcular_rentabilidad


def test_rentable_en_fbm_y_fba():
    r = calcular_rentabilidad(precio_amazon=30.0, precio_proveedor=10.0, costo_envio_fbm=4.0, fba_fee_fijo=3.5)
    # Comisión Amazon 15 % = 4,50 €
    assert r["beneficio_fbm"] == pytest.approx(30 - 4.5 - 10 - 4)
    assert r["beneficio_fba"] == pytest.approx(30 - 4.5 - 3.5 - 10)
    assert r["rentable"] == "si"
    assert r["razon_rechazo"] is None


def test_no_rentable_si_el_margen_no_llega():
    r = calcular_rentabilidad(precio_amazon=12.0, precio_proveedor=10.0, costo_envio_fbm=4.0, fba_fee_fijo=3.0)
    assert r["rentable"] == "no"
    assert r["son_rentables"] is False
    assert "No rentable" in r["razon_rechazo"]


def test_solo_fbm_cuando_la_tarifa_fba_se_come_el_beneficio():
    r = calcular_rentabilidad(precio_amazon=20.0, precio_proveedor=10.0, costo_envio_fbm=1.0, fba_fee_fijo=7.0)
    assert r["rentable"] == "solo_fbm"


def test_comision_minima_de_amazon():
    r = calcular_rentabilidad(precio_amazon=1.0, precio_proveedor=0.1)
    # 15 % de 1 € son 0,15 €, pero Amazon cobra como mínimo 0,30 €
    assert r["beneficio_fba"] == pytest.approx(1.0 - 0.30 - 0.1)


def test_tarifa_fba_por_tamano_y_peso():
    pequeno = calcular_fba_fee(peso_g=100, largo_cm=10, ancho_cm=8, alto_cm=3)
    grande = calcular_fba_fee(peso_g=9000, largo_cm=60, ancho_cm=40, alto_cm=30)
    assert 0 < pequeno < grande
    assert calcular_fba_fee(None, None, None, None) == pytest.approx(4.50)


@pytest.mark.parametrize("url,asin", [
    ("https://www.amazon.es/dp/B0DEMO0001", "B0DEMO0001"),
    ("https://www.amazon.de/Producto-Ejemplo/dp/B0DEMO0002/ref=sr_1_1?keywords=x", "B0DEMO0002"),
    ("https://www.amazon.fr/gp/product/B0DEMO0003", "B0DEMO0003"),
])
def test_extrae_asin(url, asin):
    assert extract_asin(url) == asin


def test_dominio_y_normalizacion():
    assert get_amazon_domain("https://www.amazon.it/dp/B0DEMO0001") == "amazon.it"
    assert normalize_amazon_url("https://www.amazon.es/Producto/dp/B0DEMO0001?th=1") == "https://www.amazon.es/dp/B0DEMO0001"
