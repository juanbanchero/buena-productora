"""Tests de seleccion.py con los textos REALES del POS (evento No Art, 09/12/2026)
y de la planilla de Buena. Correr: python -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from seleccion import SeleccionError, elegir_sector, elegir_tarifa, normalizar  # noqa: E402

NBSP = ' '

# Sectores tal cual los lista el POS (orden incluido).
SECTORES_POS = ['Campo General', 'Mesas Vip Stage', 'Vip Buena', 'Vip Stage', 'Vip Standing']

# Tarifas de "Vip Stage": el DOM trae NBSP después de "$"; Selenium .text lo
# devuelve como espacio común. Probamos las dos formas.
TARIFAS_VIP_STAGE_DOM = [
    f'Buena - ${NBSP}325.000,00 + ${NBSP}32.500,00',
    f'F&F - ${NBSP}325.000,00 + ${NBSP}0,00',
    f'F&F - ${NBSP}285.000,00 + ${NBSP}0,00',
    f'Buena - ${NBSP}285.000,00 + ${NBSP}28.500,00',
    f'Buena - ${NBSP}0,00 + ${NBSP}0,00',
    f'RRPP - ${NBSP}0,00 + ${NBSP}0,00',
    f'Cortesía - ${NBSP}0,00 + ${NBSP}0,00',
]
TARIFAS_VIP_STAGE_SELENIUM = [t.replace(NBSP, ' ') for t in TARIFAS_VIP_STAGE_DOM]

# Valor de la hoja Nominadas (con NBSP, como lo dejó la validación) e Innominadas (espacio común).
VALOR_NOMINADAS = f'Cortesía - ${NBSP}0,00 + ${NBSP}0,00'
VALOR_INNOMINADAS = 'Cortesía - $ 0,00 + $ 0,00'


def xpath_viejo(sector, opciones):
    """Lo que hacía v1.1.4: primer <li> cuyo texto en minúsculas CONTIENE el
    sector; si ninguno, el primero de la lista."""
    for i, o in enumerate(opciones):
        if sector.lower() in o.lower():
            return i
    return 0


class TestBugVipStage(unittest.TestCase):
    def test_reproduce_el_bug_de_produccion(self):
        # v1.1.4 elegía "Mesas Vip Stage" (sector sin tarifas) para "Vip Stage".
        self.assertEqual(SECTORES_POS[xpath_viejo('Vip Stage', SECTORES_POS)], 'Mesas Vip Stage')

    def test_vip_stage_elige_vip_stage(self):
        self.assertEqual(SECTORES_POS[elegir_sector('Vip Stage', SECTORES_POS)], 'Vip Stage')

    def test_mesas_vip_stage_sigue_andando(self):
        self.assertEqual(SECTORES_POS[elegir_sector('Mesas Vip Stage', SECTORES_POS)], 'Mesas Vip Stage')

    def test_tolera_mayusculas_espacios_e_invisibles(self):
        for v in ['VIP STAGE', ' vip  stage ', f'Vip{NBSP}Stage', 'Vip Stage​', '﻿Vip Stage']:
            self.assertEqual(SECTORES_POS[elegir_sector(v, SECTORES_POS)], 'Vip Stage', repr(v))

    def test_resto_de_sectores_de_la_planilla(self):
        self.assertEqual(SECTORES_POS[elegir_sector('Vip Buena', SECTORES_POS)], 'Vip Buena')
        self.assertEqual(SECTORES_POS[elegir_sector('Vip Standing', SECTORES_POS)], 'Vip Standing')
        self.assertEqual(SECTORES_POS[elegir_sector('Campo General', SECTORES_POS)], 'Campo General')
        # La validación de Innominadas dice "General": única candidata -> Campo General.
        self.assertEqual(SECTORES_POS[elegir_sector('General', SECTORES_POS)], 'Campo General')


class TestSectorSinAdivinar(unittest.TestCase):
    def test_sector_inexistente_falla_en_vez_de_usar_el_primero(self):
        # v1.1.4 mandaba "Parking Vip" al primer sector (Campo General) y emitía ahí.
        self.assertEqual(xpath_viejo('Parking Vip', SECTORES_POS), 0)
        with self.assertRaises(SeleccionError) as ctx:
            elegir_sector('Parking Vip', SECTORES_POS)
        self.assertIn('no existe', str(ctx.exception))

    def test_sector_ambiguo_falla(self):
        # "Stage" está en dos sectores y no es exacto con ninguno.
        with self.assertRaises(SeleccionError) as ctx:
            elegir_sector('Stage', SECTORES_POS)
        self.assertIn('ambiguo', str(ctx.exception))

    def test_sector_vacio_falla(self):
        with self.assertRaises(SeleccionError):
            elegir_sector('', SECTORES_POS)


class TestCortesiaCero(unittest.TestCase):
    def _elige(self, valor, opciones):
        return opciones[elegir_tarifa(valor, opciones)]

    def test_valor_con_nbsp_contra_texto_selenium(self):
        # Antes: == byte a byte fallaba y dependía del fallback por nombre.
        self.assertNotEqual(VALOR_NOMINADAS, TARIFAS_VIP_STAGE_SELENIUM[-1])
        self.assertEqual(self._elige(VALOR_NOMINADAS, TARIFAS_VIP_STAGE_SELENIUM),
                         TARIFAS_VIP_STAGE_SELENIUM[-1])

    def test_valor_sin_nbsp_contra_dom(self):
        self.assertEqual(self._elige(VALOR_INNOMINADAS, TARIFAS_VIP_STAGE_DOM), TARIFAS_VIP_STAGE_DOM[-1])

    def test_variantes_tipeadas_de_la_cortesia(self):
        for v in ['Cortesía', 'cortesia', 'CORTESÍA - $0 + $0', 'Cortesía - $ 0,00',
                  'Cortesía-$0,00+$0,00', f'Cortesía{NBSP}-{NBSP}${NBSP}0,00 + $ 0,00',
                  'Cortesía - $ 0,00 + $ 0,00 ', '​Cortesía - $ 0,00 + $ 0,00']:
            self.assertEqual(self._elige(v, TARIFAS_VIP_STAGE_SELENIUM), TARIFAS_VIP_STAGE_SELENIUM[-1], repr(v))

    def test_buena_cero_no_elige_la_paga(self):
        # v1.1.4, ante un valor con NBSP, "preferia la opción con precio real":
        # "Buena - $ 0,00" terminaba en "Buena - $ 285.000,00". Ahora elige la de $0.
        valor = f'Buena - ${NBSP}0,00 + ${NBSP}0,00'
        self.assertEqual(self._elige(valor, TARIFAS_VIP_STAGE_SELENIUM), 'Buena - $ 0,00 + $ 0,00')
        self.assertEqual(self._elige('Buena - $0', TARIFAS_VIP_STAGE_SELENIUM), 'Buena - $ 0,00 + $ 0,00')

    def test_nombre_solo_con_varias_tarifas_es_ambiguo(self):
        with self.assertRaises(SeleccionError) as ctx:
            elegir_tarifa('Buena', TARIFAS_VIP_STAGE_SELENIUM)
        self.assertIn('ambigua', str(ctx.exception))

    def test_tarifa_paga_por_monto(self):
        self.assertEqual(self._elige('F&F - $ 285.000,00 + $ 0,00', TARIFAS_VIP_STAGE_SELENIUM),
                         'F&F - $ 285.000,00 + $ 0,00')
        self.assertEqual(self._elige('F&F - $285000', TARIFAS_VIP_STAGE_SELENIUM),
                         'F&F - $ 285.000,00 + $ 0,00')

    def test_sector_sin_tarifas(self):
        # Lo que pasaba al caer en "Mesas Vip Stage".
        with self.assertRaises(SeleccionError) as ctx:
            elegir_tarifa(VALOR_NOMINADAS, [])
        self.assertIn('no tiene tarifas', str(ctx.exception))

    def test_tarifa_inexistente(self):
        with self.assertRaises(SeleccionError):
            elegir_tarifa('Invitación - $ 0,00', TARIFAS_VIP_STAGE_SELENIUM)

    def test_valor_numerico_cero(self):
        # gspread devuelve 0 (int) si la celda es número: no hay forma de saber
        # cuál de las tres tarifas de $0 quiso. Falla con mensaje, no adivina.
        with self.assertRaises(SeleccionError):
            elegir_tarifa(0, TARIFAS_VIP_STAGE_SELENIUM)


class TestNormalizar(unittest.TestCase):
    def test_nbsp_y_espacios(self):
        self.assertEqual(normalizar(VALOR_NOMINADAS), normalizar(VALOR_INNOMINADAS))
        self.assertEqual(normalizar(None), '')


if __name__ == '__main__':
    unittest.main()
