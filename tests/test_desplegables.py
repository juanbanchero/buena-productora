"""Tests de lo que seleccion.py sabe de la página de venta: dónde está cada
desplegable y cómo se compara una función (fecha y hora).

Los ids y textos son los del POS después de su migración del 20-25/12/2026
(leídos del bundle público de producción) y los del log que mandó Buena el
31/12/2026 ("No se encontró el selector de Sector").
Correr: python -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from seleccion import (  # noqa: E402
    CAMPO_FUNCION, CAMPO_SECTOR, CAMPO_TIPO_DOCUMENTO, SeleccionError,
    elegir_exacta, elegir_forma_de_pago, elegir_funcion, elegir_tipo_documento,
    fechas_coinciden, normalizar, normalizar_fecha, numero_de_compra,
    ubicar_desplegable)

NNBSP, NBSP = '\u202f', '\u00a0'

# ids de los botones de desplegable, en el orden de la página
POS_NUEVO = ['items.0.show', 'items.0.sector']
POS_NUEVO_CON_ASISTENTES = ['items.0.show', 'items.0.sector', 'holders.0.documentType']
POS_VIEJO = ['headlessui-listbox-button-:r1:', 'headlessui-listbox-button-:r3:']
POS_VIEJO_CON_ASISTENTES = POS_VIEJO + ['headlessui-listbox-button-:r9:']
EVENTO_CON_CALENDARIO = ['items.0.sector']      # sin desplegable de función
EVENTO_CON_MAPA = ['items.0.show']              # sin desplegable de sector

# La función como la escribe Chrome en español y como está en la planilla
FUNCION_CHROME = f'5/1/2027, 7:00{NNBSP}p.{NBSP}m.'
FUNCION_PLANILLA = '5/1/2027, 7:00 p.m.'
FUNCIONES_POS = [FUNCION_CHROME, f'6/1/2027, 7:00{NNBSP}p.{NBSP}m.']


class TestUbicarDesplegable(unittest.TestCase):
    def test_pos_nuevo_por_nombre_de_campo(self):
        self.assertEqual(ubicar_desplegable(POS_NUEVO, *CAMPO_FUNCION), 0)
        self.assertEqual(ubicar_desplegable(POS_NUEVO, *CAMPO_SECTOR), 1)
        self.assertEqual(ubicar_desplegable(POS_NUEVO_CON_ASISTENTES, *CAMPO_TIPO_DOCUMENTO), 2)

    def test_pos_nuevo_no_depende_del_orden(self):
        ids = ['items.0.sector', 'holders.0.documentType', 'items.0.show']
        self.assertEqual(ubicar_desplegable(ids, *CAMPO_FUNCION), 2)
        self.assertEqual(ubicar_desplegable(ids, *CAMPO_SECTOR), 0)
        self.assertEqual(ubicar_desplegable(ids, *CAMPO_TIPO_DOCUMENTO), 1)

    def test_pos_viejo_por_posicion(self):
        self.assertEqual(ubicar_desplegable(POS_VIEJO, *CAMPO_FUNCION), 0)
        self.assertEqual(ubicar_desplegable(POS_VIEJO, *CAMPO_SECTOR), 1)
        # El tipo de documento era "el último desplegable"
        self.assertEqual(ubicar_desplegable(POS_VIEJO_CON_ASISTENTES, *CAMPO_TIPO_DOCUMENTO), 2)

    def test_sin_desplegables(self):
        # Lo que encontraba v1.1.5 en el POS nuevo: nada.
        for campo in (CAMPO_FUNCION, CAMPO_SECTOR, CAMPO_TIPO_DOCUMENTO):
            self.assertIsNone(ubicar_desplegable([], *campo))

    def test_un_solo_desplegable_viejo_no_tiene_sector(self):
        self.assertIsNone(ubicar_desplegable(POS_VIEJO[:1], *CAMPO_SECTOR))

    def test_evento_con_calendario_no_confunde_sector_con_funcion(self):
        # Por posición, "el primero" sería el sector: abrirlo como función
        # compararía fechas contra nombres de sector.
        self.assertIsNone(ubicar_desplegable(EVENTO_CON_CALENDARIO, *CAMPO_FUNCION))
        self.assertEqual(ubicar_desplegable(EVENTO_CON_CALENDARIO, *CAMPO_SECTOR), 0)

    def test_evento_con_mapa_no_tiene_sector(self):
        self.assertIsNone(ubicar_desplegable(EVENTO_CON_MAPA, *CAMPO_SECTOR))

    def test_no_confunde_campos_que_terminan_parecido(self):
        self.assertIsNone(ubicar_desplegable(['items.0.subsector'], *CAMPO_SECTOR))
        self.assertIsNone(ubicar_desplegable(['items.0.workshow'], *CAMPO_FUNCION))

    def test_segunda_fila_de_items_usa_la_primera(self):
        ids = ['items.0.show', 'items.0.sector', 'items.1.show', 'items.1.sector']
        self.assertEqual(ubicar_desplegable(ids, *CAMPO_SECTOR), 1)


class TestFuncion(unittest.TestCase):
    def test_la_fila_del_log_contra_chrome_en_espanol(self):
        # "p.m." de la planilla vs "p. m." con espacio angosto y duro del POS
        self.assertTrue(fechas_coinciden(FUNCION_PLANILLA, FUNCION_CHROME))
        self.assertEqual(elegir_funcion(FUNCION_PLANILLA, FUNCIONES_POS), 0)

    def test_funcion_en_ascii_puro_como_se_vio_en_el_pos(self):
        # 1/1/2027, con sesión: el POS mostró "5/1/2027, 7:00 p.m." sin espacio
        # angosto ni duro (evento 20200) y "27/2/2027, 4:00 p.m." (20028).
        self.assertEqual(elegir_funcion('5/1/2027, 7:00 p.m.', ['5/1/2027, 7:00 p.m.']), 0)
        self.assertEqual(elegir_funcion('27/2/2027, 4:00 p.m.', ['27/2/2027, 4:00 p.m.']), 0)
        self.assertEqual(normalizar_fecha('5/1/2027, 7:00 p.m.'), '01/05/2027, 7:00 PM')
        self.assertEqual(normalizar_fecha('27/2/2027, 4:00 p.m.'), '02/27/2027, 4:00 PM')
        # La misma función escrita de otra forma en la planilla
        for texto in ['5/1/2027, 7:00 p. m.', '5/1/2027, 19:00', '05/01/2027, 7:00 PM', FUNCION_CHROME]:
            self.assertTrue(fechas_coinciden(texto, '5/1/2027, 7:00 p.m.'), repr(texto))
        # Otra función no entra
        with self.assertRaises(SeleccionError):
            elegir_funcion('27/2/2027, 4:00 p.m.', ['5/1/2027, 7:00 p.m.'])

    def test_sector_vacio_del_pos_es_un_caracter_invisible(self):
        # El botón de un desplegable sin elegir muestra U+200C: vale como vacío
        self.assertEqual(normalizar('\u200c'), '')

    def test_formas_de_escribir_la_misma_hora(self):
        for texto in ['5/1/2027, 7:00 p. m.', '5/1/2027, 7:00 PM', '5/1/2027, 7:00pm',
                      '05/01/2027, 07:00 p.m.', ' 5/1/2027,  7:00 p.m. ', '5/1/2027, 19:00',
                      f'5/1/2027,{NBSP}7:00{NBSP}p.m.', '5/1/2027, 7:00 P.M.', '2027-01-05 19:00']:
            self.assertTrue(fechas_coinciden(texto, FUNCION_CHROME), repr(texto))

    def test_otro_dia_u_otra_hora_no_coincide(self):
        for texto in ['6/1/2027, 7:00 p.m.', '5/1/2027, 7:00 a.m.', '5/1/2027, 7:30 p.m.',
                      '5/1/2026, 7:00 p.m.', '5/2/2027, 7:00 p.m.']:
            self.assertFalse(fechas_coinciden(texto, FUNCION_CHROME), repr(texto))

    def test_cambio_de_anio_no_afecta(self):
        # La comparación no usa la fecha de hoy: 31/12 y 1/1 dan lo mismo.
        self.assertEqual(normalizar_fecha('31/12/2026, 11:30 p.m.'), '12/31/2026, 11:30 PM')
        self.assertEqual(normalizar_fecha('1/1/2027, 12:30 a.m.'), '01/01/2027, 12:30 AM')

    def test_dia_y_mes_no_se_dan_vuelta(self):
        # 5/1 es 5 de enero; nunca coincide con el 1 de mayo.
        self.assertFalse(fechas_coinciden('5/1/2027, 7:00 p.m.', '1/5/2027, 7:00 p.m.'))

    def test_funcion_con_nombre(self):
        # El POS antepone el nombre de la función si tiene: se compara entera.
        pos = f'Noche 1 ({FUNCION_CHROME})'
        self.assertTrue(fechas_coinciden('Noche 1 (5/1/2027, 7:00 p.m.)', pos))
        self.assertFalse(fechas_coinciden('Noche 2 (5/1/2027, 7:00 p.m.)', pos))

    def test_sin_funcion_en_la_planilla_usa_la_primera(self):
        self.assertEqual(elegir_funcion('', FUNCIONES_POS), 0)
        self.assertEqual(elegir_funcion(None, FUNCIONES_POS), 0)

    def test_funcion_inexistente_lista_las_opciones(self):
        with self.assertRaises(SeleccionError) as ctx:
            elegir_funcion('9/1/2027, 7:00 p.m.', FUNCIONES_POS)
        self.assertIn('no existe', str(ctx.exception))
        self.assertIn('6/1/2027', str(ctx.exception))

    def test_funcion_repetida_no_adivina(self):
        with self.assertRaises(SeleccionError) as ctx:
            elegir_funcion(FUNCION_PLANILLA, [FUNCION_CHROME, '5/1/2027, 19:00'])
        self.assertIn('ambigua', str(ctx.exception))

    def test_evento_sin_funciones(self):
        with self.assertRaises(SeleccionError):
            elegir_funcion(FUNCION_PLANILLA, [])


class TestTipoDeDocumento(unittest.TestCase):
    TIPOS = ['DNI', 'CI', 'Pasaporte', 'Otro']

    def test_exacto_sin_importar_mayusculas_ni_espacios(self):
        self.assertEqual(elegir_exacta('dni', self.TIPOS, 'Tipo de documento'), 0)
        self.assertEqual(elegir_exacta(' Pasaporte ', self.TIPOS, 'Tipo de documento'), 2)

    def test_no_aproxima(self):
        # "Pasap" no es "Pasaporte": con documentos no se adivina.
        for valor in ['Pasap', 'Cedula', 'DNI argentino']:
            with self.assertRaises(SeleccionError):
                elegir_exacta(valor, self.TIPOS, 'Tipo de documento')

    def test_fila_sin_tipo(self):
        with self.assertRaises(SeleccionError) as ctx:
            elegir_exacta('', self.TIPOS, 'Tipo de documento')
        self.assertIn('no tiene Tipo de documento', str(ctx.exception))

    def test_evento_que_no_acepta_el_tipo_lo_dice_sin_vueltas(self):
        # 1/1/2027, evento de Uruguay: la planilla decía DNI
        uruguay = ['CI', 'Pasaporte', 'Otro']
        with self.assertRaises(SeleccionError) as ctx:
            elegir_tipo_documento('DNI', uruguay)
        self.assertEqual(
            str(ctx.exception),
            "Este evento no acepta el tipo de documento 'DNI': el POS ofrece CI, Pasaporte, Otro. "
            "Corregí la columna 'Tipo' de la fila")
        self.assertEqual(elegir_tipo_documento('ci', uruguay), 0)
        with self.assertRaises(SeleccionError) as ctx:
            elegir_tipo_documento('', uruguay)
        self.assertIn('no tiene Tipo de documento', str(ctx.exception))


class TestFormaDePago(unittest.TestCase):
    """Pantalla "Forma de pago": la ticketera paga con Cortesía o no paga."""
    FORMAS = ['Débito', 'Crédito', 'Efectivo', 'Transferencia bancaria', 'Cortesía']

    def test_cortesia(self):
        self.assertEqual(elegir_forma_de_pago('Cortesía', self.FORMAS), 4)

    def test_sin_tilde_o_con_otro_espaciado(self):
        self.assertEqual(elegir_forma_de_pago('Cortesía', ['Efectivo', ' CORTESIA\u00a0']), 1)

    def test_gateway_con_nombre_propio(self):
        self.assertEqual(elegir_forma_de_pago('Cortesía', ['Efectivo', 'Cortesía Buena']), 1)

    def test_la_exacta_gana_sobre_la_que_la_contiene(self):
        self.assertEqual(elegir_forma_de_pago('Cortesía', ['Cortesía sponsors', 'Cortesía']), 1)

    def test_si_no_esta_no_elige_otra(self):
        with self.assertRaises(SeleccionError) as ctx:
            elegir_forma_de_pago('Cortesía', self.FORMAS[:4])
        self.assertIn("no ofrece la forma de pago 'Cortesía'", str(ctx.exception))
        self.assertIn('Débito, Crédito, Efectivo, Transferencia bancaria', str(ctx.exception))

    def test_evento_sin_formas_de_pago(self):
        with self.assertRaises(SeleccionError) as ctx:
            elegir_forma_de_pago('Cortesía', [])
        self.assertIn('Ofrece: ninguna', str(ctx.exception))

    def test_dos_que_la_contienen_no_adivina(self):
        with self.assertRaises(SeleccionError) as ctx:
            elegir_forma_de_pago('Cortesía', ['Cortesía A', 'Cortesía B'])
        self.assertIn('más de una', str(ctx.exception))


class TestNumeroDeCompra(unittest.TestCase):
    def test_el_del_resumen_de_compra(self):
        self.assertEqual(numero_de_compra('#48213'), '#48213')
        self.assertEqual(numero_de_compra(' # 48213 '), '#48213')

    def test_el_encabezado_del_pago_no_es_un_ticket(self):
        # "Compra: #48213" está en la página desde que se reserva
        self.assertIsNone(numero_de_compra('Compra: #48213'))

    def test_otros_textos(self):
        for texto in ['', None, '#', '48213', '#2 de 2', 'Cortesía - $ 0,00 + $ 0,00 #2']:
            self.assertIsNone(numero_de_compra(texto), texto)


if __name__ == '__main__':
    unittest.main()
