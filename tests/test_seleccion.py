"""Tests de seleccion.py con los textos REALES del POS (evento No Art, 09/12/2026)
y de la planilla de Buena. Correr: python -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from seleccion import (  # noqa: E402
    SeleccionError, elegir_sector, elegir_tarifa, normalizar, resolver_tarifa)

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


# Tarifas de "General" del evento 20028 tal cual las mostró el POS el 1/1/2027
# (vistas con sesión, en solo lectura): dos se llaman "Buena".
TARIFAS_BA = [
    'Buena - $ 185.000,00 + $ 18.500,00',
    'ENTRADA GENERAL FASE 1 - $ 170.000,00 + $ 17.000,00',
    'Buena - $ 145.000,00 + $ 14.500,00',
]


class TestDosTarifasConElMismoNombre(unittest.TestCase):
    """Dos "Buena" con distinto precio: decide el precio, nunca el orden."""

    def _elige(self, valor, opciones=TARIFAS_BA):
        return opciones[elegir_tarifa(valor, opciones)]

    def test_valor_completo_elige_la_de_ese_precio(self):
        for tarifa in TARIFAS_BA:
            self.assertEqual(self._elige(tarifa), tarifa)
            # Y con el espacio duro que a veces trae el POS después de "$"
            self.assertEqual(self._elige(tarifa, [t.replace('$ ', f'${NBSP}') for t in TARIFAS_BA]),
                             tarifa.replace('$ ', f'${NBSP}'))

    def test_nombre_y_precio_sin_cargo(self):
        self.assertEqual(self._elige('Buena - $ 145.000,00'), TARIFAS_BA[2])
        self.assertEqual(self._elige('buena - $185.000'), TARIFAS_BA[0])
        self.assertEqual(self._elige('Buena - 145000'), TARIFAS_BA[2])

    def test_nombre_solo_no_elige_ninguna(self):
        with self.assertRaises(SeleccionError) as ctx:
            elegir_tarifa('Buena', TARIFAS_BA)
        mensaje = str(ctx.exception)
        self.assertIn('ambigua', mensaje)
        self.assertIn('185.000,00', mensaje)
        self.assertIn('145.000,00', mensaje)

    def test_precio_que_no_es_de_ninguna_no_cae_en_la_mas_parecida(self):
        for valor in ['Buena - $ 150.000,00 + $ 15.000,00',   # precio inexistente
                      'Buena - $ 185.000,00 + $ 14.500,00',   # precio de una, cargo de la otra
                      'Buena 185000']:                        # sin el guion: no se interpreta
            with self.assertRaises(SeleccionError, msg=valor) as ctx:
                elegir_tarifa(valor, TARIFAS_BA)
            self.assertIn('no existe', str(ctx.exception))

    def test_la_que_tiene_nombre_unico_se_puede_pedir_por_nombre(self):
        self.assertEqual(self._elige('Entrada General Fase 1'), TARIFAS_BA[1])

    def test_tarifa_que_el_pos_dejo_elegida_sola(self):
        # Sector con una sola tarifa: el POS la deja puesta y la ticketera la
        # compara con la planilla como si fuera la única opción.
        puesta = ['Buena - $ 250.000,00 + $ 25.000,00']
        self.assertEqual(elegir_tarifa('Buena - $ 250.000,00 + $ 25.000,00', puesta), 0)
        self.assertEqual(elegir_tarifa('Buena', puesta), 0)
        with self.assertRaises(SeleccionError):
            elegir_tarifa('Cortesía - $ 0,00 + $ 0,00', puesta)
        with self.assertRaises(SeleccionError):
            elegir_tarifa('Buena - $ 185.000,00 + $ 18.500,00', puesta)


# Tarifas del evento 20200 tal cual las mostró el POS el 1/1/2027 (vistas con
# sesión, eligiendo el sector sin continuar). En General hay dos "Cortesía"
# con el mismo texto: en el POS son tarifas distintas (otro id), pero en la
# página nada las distingue salvo el orden.
CORTESIA = 'Cortesía - $ 0,00 + $ 0,00'
TARIFAS_PDE_GENERAL = [
    'Buena - $ 280.000,00 + $ 28.000,00',
    'Buena - $ 240.000,00 + $ 24.000,00',
    CORTESIA,
    CORTESIA,
    'Buena - $ 0,00 + $ 0,00',
]
TARIFAS_PDE_VIP = ['Buena - $ 340.000,00 + $ 34.000,00', CORTESIA, 'Buena - $ 0,00 + $ 0,00']


class TestTarifasIdenticas(unittest.TestCase):
    """v1.1.7: toda cortesía en General fallaba con "es ambigua … Poné el valor
    completo", aunque el valor ya estuviera completo."""

    def test_sin_decir_cual_es_la_primera_con_aviso(self):
        for valor in [CORTESIA, f'Cortesía - ${NBSP}0,00 + ${NBSP}0,00', 'Cortesía', 'cortesia - $0']:
            t = resolver_tarifa(valor, TARIFAS_PDE_GENERAL)
            self.assertEqual((t.indice, t.iguales, t.posicion), (2, 2, None), repr(valor))
            self.assertIn("2 tarifas iguales 'Cortesía - $ 0,00 + $ 0,00'", t.aviso)
            self.assertIn('se usó la 1.ª', t.aviso)
            self.assertIn('#2', t.aviso)
            self.assertEqual(elegir_tarifa(valor, TARIFAS_PDE_GENERAL), 2)

    def test_la_planilla_elige_con_numeral(self):
        for valor, indice in [(CORTESIA + ' #2', 3), (CORTESIA + '#2', 3), ('Cortesía #2', 3),
                              (CORTESIA + f'{NBSP}# 2 ', 3), (CORTESIA + ' #1', 2), ('cortesia #1', 2)]:
            t = resolver_tarifa(valor, TARIFAS_PDE_GENERAL)
            self.assertEqual(t.indice, indice, repr(valor))
            self.assertEqual(t.iguales, 2)
            self.assertIsNone(t.aviso, "la eligió la planilla: sin aviso")

    def test_numeral_fuera_de_rango(self):
        for valor in [CORTESIA + ' #3', CORTESIA + ' #0']:
            with self.assertRaises(SeleccionError, msg=valor) as ctx:
                resolver_tarifa(valor, TARIFAS_PDE_GENERAL)
            self.assertIn('hay 2', str(ctx.exception))
        # En Vip Buena hay una sola Cortesía: la #2 no existe, la #1 sí
        with self.assertRaises(SeleccionError) as ctx:
            resolver_tarifa(CORTESIA + ' #2', TARIFAS_PDE_VIP)
        self.assertIn('no existe la #2', str(ctx.exception))
        self.assertEqual(resolver_tarifa(CORTESIA + ' #1', TARIFAS_PDE_VIP).indice, 1)

    def test_una_sola_no_avisa(self):
        t = resolver_tarifa(CORTESIA, TARIFAS_PDE_VIP)
        self.assertEqual((t.indice, t.iguales, t.posicion, t.aviso), (1, 1, None, None))
        t = resolver_tarifa('Buena - $ 0,00 + $ 0,00', TARIFAS_PDE_GENERAL)
        self.assertEqual((t.indice, t.iguales, t.aviso), (4, 1, None))

    def test_el_numeral_no_elige_entre_precios_distintos(self):
        # "Buena" son tres tarifas de distinto precio: ni sola ni con #N.
        for valor in ['Buena', 'Buena #1', 'Buena #2']:
            for tarifas in (TARIFAS_PDE_GENERAL, TARIFAS_PDE_VIP, TARIFAS_BA):
                with self.assertRaises(SeleccionError, msg=valor) as ctx:
                    resolver_tarifa(valor, tarifas)
                self.assertIn('ambigua', str(ctx.exception))

    def test_identicas_mezcladas_con_otra_de_distinto_precio(self):
        tarifas = ['Buena - $ 100,00 + $ 10,00', 'Buena - $ 0,00 + $ 0,00', 'Buena - $ 0,00 + $ 0,00']
        with self.assertRaises(SeleccionError):
            resolver_tarifa('Buena', tarifas)               # tres, no todas iguales
        self.assertEqual(resolver_tarifa('Buena - $0', tarifas).indice, 1)    # las dos de $0: la 1.ª
        self.assertEqual(resolver_tarifa('Buena - $0 #2', tarifas).indice, 2)
        self.assertEqual(resolver_tarifa('Buena - $ 100,00', tarifas).indice, 0)

    def test_una_tarifa_que_de_verdad_termina_en_numeral(self):
        # Si el POS tiene una tarifa llamada así, el texto entero gana.
        tarifas = ['Mesa #2 - $ 0,00 + $ 0,00', 'Mesa #1 - $ 0,00 + $ 0,00', 'Pack #2']
        self.assertEqual(resolver_tarifa('Mesa #2', tarifas).indice, 0)
        self.assertEqual(resolver_tarifa('Pack #2', tarifas).indice, 2)

    def test_inexistente_con_numeral(self):
        with self.assertRaises(SeleccionError) as ctx:
            resolver_tarifa('Invitación #2', TARIFAS_PDE_GENERAL)
        self.assertIn('no existe', str(ctx.exception))


class TestNormalizar(unittest.TestCase):
    def test_nbsp_y_espacios(self):
        self.assertEqual(normalizar(VALOR_NOMINADAS), normalizar(VALOR_INNOMINADAS))
        self.assertEqual(normalizar(None), '')


if __name__ == '__main__':
    unittest.main()
