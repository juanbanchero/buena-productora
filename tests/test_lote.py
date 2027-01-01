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


if __name__ == '__main__':
    unittest.main()
