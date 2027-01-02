"""El lote se corta solo cuando el POS no muestra el formulario esperado.

Sin Chrome: se reemplaza la emisión por una que falla como fallaría cada fila.
Necesita poder importar main (Selenium, gspread, tkinter); si no, se saltea.
Correr: python -m unittest tests.test_lote -v"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import main
    FALTA = None
except Exception as e:
    FALTA = f"faltan dependencias: {e}"


class HojaFalsa:
    """Lo mínimo de una hoja de gspread: filas y las celdas que se escriben."""

    def __init__(self, filas):
        self.filas = filas
        self.escrito = {}

    def worksheet(self, nombre):
        return self

    def get_all_records(self):
        return self.filas

    def row_values(self, fila):
        return list(self.filas[0].keys())

    def update_cell(self, fila, columna, valor):
        self.escrito[(fila, columna)] = valor


def filas(n):
    return [{'Nombre': 'A', 'Apellido': 'B', 'DNI': str(1000 + i), 'Tipo': 'DNI', 'Mail': '',
             'Función': '5/1/2027, 7:00 p.m.', 'Sector': 'General', 'Cantidad': 1,
             'Valor': 'Cortesía', 'Resultado': '', 'Código': ''} for i in range(n)]


@unittest.skipIf(FALTA, FALTA)
class TestCorteDeLote(unittest.TestCase):
    def setUp(self):
        self.auto = main.TicketAutomation(headless_mode=True)
        self.registro = []
        self.auto.log = self.registro.append
        self.auto.sheet = HojaFalsa(filas(10))
        self.col_resultado = list(filas(1)[0]).index('Resultado') + 1
        # Sin las pausas entre filas (se restaura al terminar cada test)
        pausa = mock.patch.object(main.time, 'sleep', lambda s: None)
        pausa.start()
        self.addCleanup(pausa.stop)
        self.intentos = 0

    def resultados(self):
        return [v for (f, c), v in sorted(self.auto.sheet.escrito.items()) if c == self.col_resultado]

    def test_pagina_inesperada_corta_a_las_tres_filas(self):
        def emitir(fila, idx):
            self.intentos += 1
            self.auto.ultimo_error = "Error - No se encontró el selector de Sector"
            self.auto.fallo_de_pagina = True
            return None
        self.auto.emitir_ticket_completo = emitir
        self.auto.process_nominadas()
        self.assertEqual(self.intentos, 3)  # no las 10
        self.assertEqual(self.resultados(), ["Error - No se encontró el selector de Sector"] * 3)
        self.assertIn('Se corta el lote', '\n'.join(self.registro))

    def test_errores_de_la_planilla_no_cortan(self):
        def emitir(fila, idx):
            self.intentos += 1
            self.auto.ultimo_error = "Error - Sector 'Platea' no existe. Opciones: General"
            return None
        self.auto.emitir_ticket_completo = emitir
        self.auto.process_nominadas()
        self.assertEqual(self.intentos, 10)
        self.assertNotIn('Se corta el lote', '\n'.join(self.registro))

    def test_una_fila_buena_en_el_medio_reinicia_la_cuenta(self):
        def emitir(fila, idx):
            self.intentos += 1
            if self.intentos % 3 == 0:
                return f'#{idx}'
            self.auto.ultimo_error = "Error - No se encontró el selector de Sector"
            self.auto.fallo_de_pagina = True
            return None
        self.auto.emitir_ticket_completo = emitir
        self.auto.process_nominadas()
        self.assertEqual(self.intentos, 10)

    def test_innominados_tambien_corta(self):
        def emitir(fila, idx):
            self.intentos += 1
            self.auto.ultimo_error = "Error - No se encontró el selector de Función"
            self.auto.fallo_de_pagina = True
            return None
        self.auto.emitir_ticket_innominado = emitir
        self.auto.process_innominadas()
        self.assertEqual(self.intentos, 3)

    # El paso de pago: cada fila que lo intenta deja una reserva tomada en el
    # POS, así que lo que es del evento o del POS corta en la primera.
    def falla_el_pago(self, fila, idx):
        self.intentos += 1
        self.auto.ultimo_error = ("Error - El POS no ofrece la forma de pago 'Cortesía' en este "
                                  "evento. Ofrece: Efectivo. La reserva #5001 quedó sin pagar en el POS")
        self.auto.fallo_de_pagina = True
        self.auto.cortar_lote = True
        return None

    def test_falla_del_paso_de_pago_corta_en_la_primera_fila(self):
        self.auto.emitir_ticket_completo = self.falla_el_pago
        self.auto.process_nominadas()
        self.assertEqual(self.intentos, 1)  # no 3: serían 3 reservas sin pagar
        self.assertEqual(len(self.resultados()), 1)
        self.assertIn("La reserva #5001 quedó sin pagar", self.resultados()[0])
        self.assertIn('Se corta el lote en la fila 2: falló el paso de pago', '\n'.join(self.registro))

    def test_falla_del_paso_de_pago_corta_tambien_en_innominados(self):
        self.auto.emitir_ticket_innominado = self.falla_el_pago
        self.auto.process_innominadas()
        self.assertEqual(self.intentos, 1)

    def test_el_corte_no_queda_pegado_para_el_lote_siguiente(self):
        self.auto.emitir_ticket_completo = self.falla_el_pago
        self.auto.process_nominadas()
        self.auto.emitir_ticket_completo = lambda fila, idx: f'#{idx}'
        self.auto.sheet.escrito.clear()
        self.auto.process_nominadas()
        self.assertEqual(self.resultados(), ['Procesado'] * 10)

    def test_pago_rechazado_de_una_fila_no_corta(self):
        def emitir(fila, idx):
            self.intentos += 1
            self.auto.ultimo_error = "Error - El POS no aceptó el pago: El pago fue rechazado"
            return None
        self.auto.emitir_ticket_completo = emitir
        self.auto.process_nominadas()
        self.assertEqual(self.intentos, 10)


@unittest.skipIf(FALTA, FALTA)
class TestAvisoEnResultado(TestCorteDeLote):
    """El aviso de "se eligió la primera de dos tarifas iguales" queda en la
    columna Resultado de ESA fila, y no se arrastra a las siguientes."""

    AVISO = "Aviso: el POS tiene 2 tarifas iguales 'Cortesía - $ 0,00 + $ 0,00' en este sector y se usó la 1.ª"

    def emitir_con_aviso_en_las_pares(self, fila, idx):
        self.intentos += 1
        if idx % 2 == 0:
            self.auto.aviso_fila = self.AVISO
        return f'#{idx}'

    def test_nominadas(self):
        self.auto.sheet = HojaFalsa(filas(4))   # filas 2 a 5 de la planilla
        self.auto.emitir_ticket_completo = self.emitir_con_aviso_en_las_pares
        self.auto.process_nominadas()
        self.assertEqual(self.resultados(), [
            f"Procesado - {self.AVISO}", "Procesado", f"Procesado - {self.AVISO}", "Procesado"])

    def test_innominadas(self):
        self.auto.sheet = HojaFalsa(filas(2))
        self.auto.emitir_ticket_innominado = self.emitir_con_aviso_en_las_pares
        self.auto.process_innominadas()
        self.assertEqual(self.resultados(), [f"Procesado - {self.AVISO}", "Procesado"])

    def test_cada_lote_vuelve_a_mirar_cuantas_tarifas_iguales_hay(self):
        self.auto.tarifas_iguales_vistas = {('general', 'cortesia - $ 0,00 + $ 0,00'): 2}
        self.auto.emitir_ticket_completo = lambda fila, idx: f'#{idx}'
        self.auto.process_nominadas()
        self.assertEqual(self.auto.tarifas_iguales_vistas, {})


if __name__ == '__main__':
    unittest.main()
