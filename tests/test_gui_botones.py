"""Los botones de la ventana no dejan correr dos cosas a la vez sobre el mismo
Chrome (conectar dos veces, emitir nominados e innominados juntos, reconectar
en medio de una emisión).

Abre la ventana de Tk un instante, sin Chrome, sin POS y sin credenciales (HOME
apunta a una carpeta vacía). Sin pantalla o sin dependencias se saltea.
Correr: python -m unittest tests.test_gui_botones -v"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import main
    FALTA = None
except Exception as e:
    FALTA = f"faltan dependencias: {e}"

EVENTOS = [{'name': 'Hernan Cattaneo Sunsetstrip BA 2027', 'id': '20028'},
           {'name': 'Hernan Cattaneo Sunsetstrip PDE 2027', 'id': '20200'}]


class HiloQueNoArranca:
    creados = []

    def __init__(self, target=None, args=()):
        self.target, self.args = target, args
        HiloQueNoArranca.creados.append(self)

    def start(self):
        pass


@unittest.skipIf(FALTA, FALTA)
class TestBotones(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        parches = [
            mock.patch.dict(os.environ, {'HOME': self._home.name}),
            mock.patch.object(main.threading, 'Thread', HiloQueNoArranca),
            mock.patch.object(main.messagebox, 'askyesno', return_value=False),
            mock.patch.object(main.messagebox, 'showerror'),
            mock.patch.object(main.messagebox, 'showwarning'),
        ]
        for p in parches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._home.cleanup)
        HiloQueNoArranca.creados = []
        try:
            self.gui = main.AutomationGUI()
        except Exception as e:
            self.skipTest(f"no se pudo abrir la ventana: {e}")
        self.addCleanup(self.gui.root.destroy)
        self.gui.email_entry.insert(0, 'prueba@example.com')
        self.gui.password_entry.insert(0, 'no-es-una-clave')
        self.gui.sheet_entry.insert(0, 'hoja-de-prueba')

    def estado(self, boton):
        return str(boton.cget('state'))

    def conectar_bien(self):
        self.gui.connect_systems()
        self.gui.automation.get_available_events = lambda: EVENTOS
        self.gui._fin_conexion(True)
        self.gui.event_listbox.selection_set(0)

    def test_al_abrir_solo_se_puede_conectar(self):
        self.assertEqual(self.estado(self.gui.connect_button), 'normal')
        for b in (self.gui.start_button, self.gui.start_innominados_button,
                  self.gui.create_template_button, self.gui.get_events_button):
            self.assertEqual(self.estado(b), 'disabled')

    def test_segundo_click_en_conectar_no_arranca_otro_chrome(self):
        self.gui.connect_systems()
        primera = self.gui.automation
        self.assertEqual(self.estado(self.gui.connect_button), 'disabled')
        self.gui.connect_systems()          # doble click / impaciencia
        self.assertEqual(len(HiloQueNoArranca.creados), 1)
        self.assertIs(self.gui.automation, primera)

    def test_el_hilo_de_conexion_recibe_su_propia_instancia(self):
        self.gui.connect_systems()
        hilo = HiloQueNoArranca.creados[0]
        self.assertIs(hilo.args[0], self.gui.automation)

    def test_ya_conectado_pregunta_antes_de_reconectar(self):
        self.conectar_bien()
        self.assertEqual(self.estado(self.gui.connect_button), 'normal')
        self.assertEqual(self.estado(self.gui.start_button), 'normal')
        sesion = self.gui.automation
        self.gui.connect_systems()          # el usuario dice que no
        main.messagebox.askyesno.assert_called_once()
        self.assertEqual(len(HiloQueNoArranca.creados), 1)
        self.assertIs(self.gui.automation, sesion)
        self.assertTrue(self.gui.conectado)

    def test_conexion_fallida_deja_conectar_de_nuevo_sin_preguntar(self):
        self.gui.connect_systems()
        self.gui._fin_conexion(False)
        self.assertEqual(self.estado(self.gui.connect_button), 'normal')
        self.assertEqual(self.estado(self.gui.start_button), 'disabled')
        self.gui.connect_systems()
        main.messagebox.askyesno.assert_not_called()
        self.assertEqual(len(HiloQueNoArranca.creados), 2)

    def test_emitiendo_no_se_puede_conectar_ni_emitir_lo_otro(self):
        self.conectar_bien()
        self.gui.start_processing()
        self.assertEqual(len(HiloQueNoArranca.creados), 2)
        for b in (self.gui.connect_button, self.gui.start_button, self.gui.start_innominados_button,
                  self.gui.create_template_button, self.gui.get_events_button):
            self.assertEqual(self.estado(b), 'disabled')
        # Aunque lleguen clicks igual, no arranca nada más
        self.gui.start_processing_innominados()
        self.gui.start_processing()
        self.gui.connect_systems()
        self.assertEqual(len(HiloQueNoArranca.creados), 2)
        # Al terminar vuelve todo
        self.gui._set_ocupado(False)
        for b in (self.gui.connect_button, self.gui.start_button, self.gui.start_innominados_button,
                  self.gui.create_template_button, self.gui.get_events_button):
            self.assertEqual(self.estado(b), 'normal')


if __name__ == '__main__':
    unittest.main()
