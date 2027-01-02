"""El código REAL de la ticketera (main.TicketAutomation) manejando un Chrome
real contra una maqueta de la página de venta del POS
(tests/fixtures/pos_venta.html). Sin sesión, sin POS y sin emitir nada.

La maqueta reproduce el DOM y los eventos del POS actual (migración del
20-25/12/2026) y del anterior; cómo se armó está en el comentario del HTML.

Necesita Selenium y Google Chrome; si faltan (p. ej. en el CI, que no instala
dependencias) los tests se saltean. Correr:

    python -m unittest tests.test_pos_dom -v
"""
import glob
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.common.by import By
    import main
    import seleccion
    FALTA = None
except Exception as e:  # Sin Selenium / tkinter / gspread: no se puede probar
    FALTA = f"faltan dependencias: {e}"

MAQUETA = pathlib.Path(__file__).parent / 'fixtures' / 'pos_venta.html'

# Como vienen las filas de la planilla de Buena.
FILA = {'Función': '5/1/2027, 7:00 p.m.', 'Sector': 'General',
        'Valor': 'Cortesía - $ 0,00 + $ 0,00'}
FUNCION_POS = '5/1/2027, 7:00\u202fp.\u00a0m.'
CORTESIA_POS = 'Cortesía - $\u00a00,00 + $\u00a00,00'


@unittest.skipIf(FALTA, FALTA)
class ConChrome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        opciones = Options()
        opciones.add_argument('--headless=new')
        opciones.add_argument('--window-size=1920,1080')
        # Que Selenium baje el driver de ESTE Chrome y no use uno viejo del PATH
        os.environ.setdefault('SE_SKIP_DRIVER_IN_PATH', 'true')
        try:
            cls.driver = webdriver.Chrome(options=opciones)
        except Exception as e:
            raise unittest.SkipTest(f"no se pudo abrir Chrome: {str(e)[:200]}")
        cls.driver.implicitly_wait(5)  # Igual que setup_driver() en producción

    @classmethod
    def tearDownClass(cls):
        cls.driver.quit()

    def setUp(self):
        self.auto = main.TicketAutomation(headless_mode=True)
        self.auto.driver = self.driver
        self.registro = []
        self.auto.log = self.registro.append
        # Los diagnósticos se guardan en ~ : que vayan a una carpeta temporal
        self._home = tempfile.TemporaryDirectory()
        self._home_real = os.environ.get('HOME')
        os.environ['HOME'] = self._home.name

    def tearDown(self):
        os.environ['HOME'] = self._home_real
        self._home.cleanup()

    def abrir(self, **params):
        query = '&'.join(f'{k}={v}' for k, v in params.items())
        self.driver.get(MAQUETA.as_uri() + ('?' + query if query else ''))

    def estado(self):
        return self.driver.execute_script('return window.estado')

    def log(self):
        return '\n'.join(self.registro)


class TestElPosCambio(ConChrome):
    """Por qué v1.1.5 dejó de andar: lo que buscaba ya no está en la página."""

    def test_v115_no_encuentra_ningun_desplegable(self):
        self.abrir()
        self.driver.implicitly_wait(0)
        try:
            viejos = self.driver.find_elements(
                By.XPATH, "//button[contains(@id, 'headlessui-listbox-button')]")
        finally:
            self.driver.implicitly_wait(5)
        # 0 botones: el paso 1 se salteaba en silencio y el paso 2 daba
        # "No se encontró el selector de Sector" (necesitaba 2).
        self.assertEqual(viejos, [])

    def test_v115_tampoco_encontraba_las_opciones(self):
        self.abrir()
        boton = self.auto._boton_desplegable(seleccion.CAMPO_FUNCION)
        self.driver.execute_script("arguments[0].click();", boton)
        opciones, _ = self.auto._leer_opciones(seleccion.XPATH_OPCION_DESPLEGABLE, timeout=3)
        self.assertEqual(len(opciones), 2)
        self.driver.implicitly_wait(0)
        try:
            self.assertEqual(self.driver.find_elements(
                By.XPATH, "//li[contains(@id, 'headlessui-listbox-option')]"), [])
        finally:
            self.driver.implicitly_wait(5)

    def test_click_de_js_ya_no_elige_la_tarifa(self):
        self.abrir()
        self.assertTrue(self.auto._seleccionar_funcion(FILA))
        self.assertIsNotNone(self.auto._seleccionar_en(
            'Sector', seleccion.CAMPO_SECTOR, lambda t: seleccion.elegir_sector('General', t)))
        boton = self.driver.find_element(By.XPATH, seleccion.XPATH_BOTON_TARIFA)
        self.driver.execute_script("arguments[0].click();", boton)
        opciones, textos = self.auto._leer_opciones(seleccion.XPATH_OPCION_TARIFA, timeout=3)
        self.assertIn(CORTESIA_POS, textos)
        # Lo que hacía v1.1.5:
        self.driver.execute_script("arguments[0].click();", opciones[textos.index(CORTESIA_POS)])
        self.assertIsNone(self.estado()['rate'])
        # Lo que hace ahora:
        self.auto._click_completo(opciones[textos.index(CORTESIA_POS)])
        self.assertEqual(self.estado()['rate'], CORTESIA_POS)


class TestFlujoConPosNuevo(ConChrome):
    def test_funcion_sector_y_tarifa(self):
        self.abrir()
        self.assertTrue(self.auto._seleccionar_funcion(FILA), self.log())
        self.assertTrue(self.auto._seleccionar_sector_y_tarifa(FILA), self.log())
        self.assertEqual(self.estado()['show'], FUNCION_POS)
        self.assertEqual(self.estado()['sector'], 'General')
        self.assertEqual(self.estado()['rate'], CORTESIA_POS)
        self.assertFalse(self.auto.fallo_de_pagina)
        # Con las tres cosas elegidas el POS habilita "Continuar"
        continuar = self.driver.find_element(
            By.XPATH, "//button[@type='submit' and contains(., 'Continuar') and contains(@class, 'self-end')]")
        self.assertTrue(continuar.is_enabled())
        self.assertEqual(self.estado()['clicksContinuar'], 0)  # el test no avanza

    def test_las_dos_filas_del_log_del_error(self):
        for sector in ('General', 'Vip Buena'):
            self.abrir()
            fila = dict(FILA, Sector=sector)
            self.assertTrue(self.auto._seleccionar_funcion(fila), self.log())
            self.assertTrue(self.auto._seleccionar_sector_y_tarifa(fila), self.log())
            self.assertEqual(self.estado()['sector'], sector)
            self.assertEqual(self.estado()['rate'], CORTESIA_POS)

    def test_sin_funcion_en_la_planilla_usa_la_primera(self):
        self.abrir()
        self.assertTrue(self.auto._seleccionar_funcion({'Función': ''}))
        self.assertEqual(self.estado()['show'], FUNCION_POS)

    def test_funcion_que_no_existe_falla_con_las_opciones(self):
        self.abrir()
        self.assertFalse(self.auto._seleccionar_funcion({'Función': '9/1/2027, 7:00 p.m.'}))
        self.assertIn("no existe", self.auto.ultimo_error)
        self.assertIn("5/1/2027", self.auto.ultimo_error)
        self.assertFalse(self.auto.fallo_de_pagina)  # es la fila, no el POS
        self.assertIsNone(self.estado()['show'])

    def test_sector_que_no_existe_no_elige_otro(self):
        self.abrir()
        self.assertTrue(self.auto._seleccionar_funcion(FILA))
        self.assertFalse(self.auto._seleccionar_sector_y_tarifa(dict(FILA, Sector='Platea')))
        self.assertIn("Sector 'Platea' no existe", self.auto.ultimo_error)
        self.assertIsNone(self.estado()['sector'])
        self.assertFalse(self.auto.fallo_de_pagina)

    def test_vip_buena_no_cae_en_mesas_vip_buena(self):
        self.abrir()
        fila = dict(FILA, Sector='Vip Buena')
        self.assertTrue(self.auto._seleccionar_funcion(fila))
        self.assertTrue(self.auto._seleccionar_sector_y_tarifa(fila), self.log())
        self.assertEqual(self.estado()['sector'], 'Vip Buena')

    def test_tarifa_ambigua_no_elige_la_paga(self):
        self.abrir()
        fila = dict(FILA, Sector='Vip Buena', Valor='Buena')
        self.assertTrue(self.auto._seleccionar_funcion(fila))
        self.assertFalse(self.auto._seleccionar_sector_y_tarifa(fila))
        self.assertIn("ambigua", self.auto.ultimo_error)
        self.assertIsNone(self.estado()['rate'])

    def test_tipo_de_documento(self):
        self.abrir()
        self.assertTrue(self.auto._seleccionar_funcion(FILA))
        self.assertTrue(self.auto._seleccionar_sector_y_tarifa(FILA))
        self.assertIsNotNone(self.auto._continuar())
        self.driver.find_element(By.XPATH, "//button[contains(., 'Cargar asistentes')]").click()
        elegido = self.auto._seleccionar_en(
            'tipo de documento', seleccion.CAMPO_TIPO_DOCUMENTO,
            lambda t: seleccion.elegir_tipo_documento('pasaporte', t))
        self.assertEqual(elegido, 'Pasaporte')
        self.assertEqual(self.estado()['documentType'], 'Pasaporte')

    def test_las_opciones_de_un_desplegable_no_traen_las_de_otro_abierto(self):
        # 1/1/2027: "Opciones de Sector" salió con la función adentro, porque
        # la lista de Función seguía abierta y se leían todas las de la página.
        self.abrir()
        self.assertTrue(self.auto._seleccionar_funcion(FILA))
        funcion = self.auto._boton_desplegable(seleccion.CAMPO_FUNCION)
        self.driver.execute_script("arguments[0].click();", funcion)  # queda abierta
        self.auto._leer_opciones(seleccion.XPATH_OPCION_DESPLEGABLE, timeout=3)
        _, textos = self.auto._abrir_desplegable('Sector', seleccion.CAMPO_SECTOR)
        self.assertEqual(textos, ['General', 'Mesas Vip Buena', 'Vip Buena'])

    def test_template_lee_funciones_sectores_y_tarifas(self):
        self.abrir()
        opciones = self.auto.extract_event_options()
        self.assertIsNotNone(opciones, self.log())
        self.assertEqual(opciones['funciones'], ['5/1/2027, 7:00 p. m.', '6/1/2027, 7:00 p. m.'])
        self.assertEqual(opciones['sectores'], ['General', 'Mesas Vip Buena', 'Vip Buena'])
        self.assertEqual(opciones['valores'], [
            'Buena - $ 50.000,00 + $ 5.000,00', 'Cortesía - $ 0,00 + $ 0,00',
            'Buena - $ 120.000,00 + $ 12.000,00', 'Buena - $ 0,00 + $ 0,00'])


class TestEventosReales(ConChrome):
    """Lo que se vio el 1/1/2027 en la pantalla de venta real, con sesión y en
    solo lectura (?evento=ba es el 20028, ?evento=pde el 20200), y lo que hace
    el POS cuando algo tiene una sola opción: lo deja elegido."""

    BA = {'Función': '27/2/2027, 4:00 p.m.', 'Sector': 'General'}
    PDE = {'Función': '5/1/2027, 7:00 p.m.'}
    VIP_UNICA = 'Buena - $ 250.000,00 + $ 25.000,00'

    def emitir_hasta_tarifa(self, fila):
        return (self.auto._seleccionar_funcion(fila)
                and self.auto._seleccionar_sector_y_tarifa(fila))

    def test_ba_arranca_con_funcion_y_sector_elegidos(self):
        self.abrir(evento='ba')
        self.assertEqual(self.estado()['show'], '27/2/2027, 4:00 p.m.')
        self.assertEqual(self.estado()['sector'], 'General')
        self.assertIsNone(self.estado()['rate'])

    def test_ba_dos_tarifas_buena_elige_la_del_precio_de_la_planilla(self):
        for valor in ('Buena - $ 185.000,00 + $ 18.500,00',
                      'Buena - $ 145.000,00 + $ 14.500,00'):
            self.abrir(evento='ba')
            self.assertTrue(self.emitir_hasta_tarifa(dict(self.BA, Valor=valor)), self.log())
            self.assertEqual(self.estado()['sector'], 'General')
            self.assertEqual(self.estado()['rate'], valor)

    def test_ba_buena_sin_precio_no_elige_ninguna(self):
        self.abrir(evento='ba')
        self.assertFalse(self.emitir_hasta_tarifa(dict(self.BA, Valor='Buena')))
        self.assertIn("ambigua", self.auto.ultimo_error)
        self.assertIn("185.000,00", self.auto.ultimo_error)
        self.assertIn("145.000,00", self.auto.ultimo_error)
        self.assertIsNone(self.estado()['rate'])

    def test_pde_sector_vacio_y_tarifa_deshabilitada_hasta_elegirlo(self):
        self.abrir(evento='pde')
        sector = self.driver.find_element(By.ID, 'items.0.sector')
        self.assertEqual(sector.get_attribute('textContent'), '\u200c')
        self.assertFalse(self.driver.find_element(
            By.XPATH, seleccion.XPATH_BOTON_TARIFA).is_enabled())
        fila = dict(self.PDE, Sector='Vip Buena', Valor='Cortesía - $ 0,00 + $ 0,00')
        self.assertTrue(self.emitir_hasta_tarifa(fila), self.log())
        self.assertEqual(self.estado()['show'], '5/1/2027, 7:00 p.m.')
        self.assertEqual(self.estado()['sector'], 'Vip Buena')
        self.assertEqual(self.estado()['rate'], 'Cortesía - $ 0,00 + $ 0,00')
        self.assertIsNone(self.auto.aviso_fila)  # en Vip Buena hay una sola Cortesía

    def test_sector_con_una_sola_tarifa_el_pos_ya_la_dejo_elegida(self):
        # El POS la elige solo y la saca de la lista ("No results"): v1.1.6
        # fallaba la fila con "el sector elegido no tiene tarifas en el POS".
        self.abrir(evento='una_tarifa')
        fila = dict(self.PDE, Sector='Vip Buena', Valor=self.VIP_UNICA)
        self.assertTrue(self.emitir_hasta_tarifa(fila), self.log())
        self.assertEqual(self.estado()['sector'], 'Vip Buena')
        self.assertEqual(self.estado()['rate'], self.VIP_UNICA)
        self.assertIn("ya la dejó elegida", self.log())

    def test_tarifa_unica_pedida_solo_por_nombre(self):
        self.abrir(evento='una_tarifa')
        fila = dict(self.PDE, Sector='Vip Buena', Valor='Buena')
        self.assertTrue(self.emitir_hasta_tarifa(fila), self.log())
        self.assertEqual(self.estado()['rate'], self.VIP_UNICA)

    def test_tarifa_unica_que_no_es_la_de_la_planilla_falla_la_fila(self):
        # Nunca se emite "con la que dejó el POS" si la planilla pide otra.
        self.abrir(evento='una_tarifa')
        fila = dict(self.PDE, Sector='Vip Buena', Valor='Cortesía - $ 0,00 + $ 0,00')
        self.assertFalse(self.emitir_hasta_tarifa(fila))
        self.assertIn("no existe en este sector", self.auto.ultimo_error)
        self.assertIn(self.VIP_UNICA, self.auto.ultimo_error)
        self.assertFalse(self.auto.fallo_de_pagina)  # es la fila, no el POS

    def test_tarifa_unica_aunque_el_pos_tarde_en_mostrarla(self):
        # Si al mirar el campo todavía está vacío, se abre la lista, que no
        # trae opciones, y se vuelve a mirar el campo.
        self.abrir(evento='una_tarifa')
        real = self.auto._tarifa_mostrada
        lecturas = []

        def tarda():
            lecturas.append(1)
            return '' if len(lecturas) == 1 else real()
        self.auto._tarifa_mostrada = tarda
        fila = dict(self.PDE, Sector='Vip Buena', Valor=self.VIP_UNICA)
        self.assertTrue(self.emitir_hasta_tarifa(fila), self.log())
        self.assertEqual(self.estado()['rate'], self.VIP_UNICA)
        # La lista no quedó abierta tapando el formulario
        self.driver.implicitly_wait(0)
        try:
            self.assertEqual(self.driver.find_elements(
                By.XPATH, "//*[contains(@id, 'headlessui-combobox-options-')]"), [])
        finally:
            self.driver.implicitly_wait(5)

    def test_evento_con_una_funcion_un_sector_y_una_tarifa(self):
        self.abrir(evento='unico')
        fila = dict(self.PDE, Sector='General', Valor='Cortesía - $ 0,00 + $ 0,00')
        self.assertTrue(self.emitir_hasta_tarifa(fila), self.log())
        self.assertEqual(self.estado()['sector'], 'General')
        self.assertEqual(self.estado()['rate'], 'Cortesía - $ 0,00 + $ 0,00')
        continuar = self.driver.find_element(
            By.XPATH, "//button[@type='submit' and contains(., 'Continuar')]")
        self.assertTrue(continuar.is_enabled())

    def test_sector_sin_tarifas_sigue_fallando(self):
        self.abrir()
        fila = dict(FILA, Sector='Mesas Vip Buena')
        self.assertFalse(self.emitir_hasta_tarifa(fila))
        self.assertIn("no tiene tarifas", self.auto.ultimo_error)

    def test_template_incluye_la_tarifa_unica_de_un_sector(self):
        self.abrir(evento='una_tarifa')
        opciones = self.auto.extract_event_options()
        self.assertIsNotNone(opciones, self.log())
        self.assertEqual(opciones['funciones'], ['5/1/2027, 7:00 p.m.'])
        self.assertEqual(opciones['sectores'], ['General', 'Vip Buena'])
        self.assertEqual(opciones['valores'], [
            'Buena - $ 150.000,00 + $ 15.000,00', 'Cortesía - $ 0,00 + $ 0,00',
            self.VIP_UNICA])

    def test_template_de_ba_trae_las_dos_buena_con_su_precio(self):
        self.abrir(evento='ba')
        opciones = self.auto.extract_event_options()
        self.assertIsNotNone(opciones, self.log())
        self.assertEqual(opciones['sectores'], ['General'])
        self.assertEqual(opciones['valores'], [
            'Buena - $ 185.000,00 + $ 18.500,00',
            'ENTRADA GENERAL FASE 1 - $ 170.000,00 + $ 17.000,00',
            'Buena - $ 145.000,00 + $ 14.500,00'])


class TestTarifasIdenticas(ConChrome):
    """Evento 20200, sector General: dos "Cortesía - $ 0,00 + $ 0,00" con el
    mismo texto. v1.1.7 fallaba toda fila de cortesía en General por ambigua."""

    CORTESIA = 'Cortesía - $ 0,00 + $ 0,00'
    PDE = {'Función': '5/1/2027, 7:00 p.m.', 'Sector': 'General'}

    def emitir_hasta_tarifa(self, fila, **params):
        self.abrir(evento='pde', **params)
        return (self.auto._seleccionar_funcion(fila)
                and self.auto._seleccionar_sector_y_tarifa(fila))

    def test_sin_decir_cual_usa_la_primera_y_avisa(self):
        for valor in (self.CORTESIA, 'Cortesía', 'Cortesía - $\u00a00,00 + $\u00a00,00'):
            self.auto.aviso_fila = None
            self.assertTrue(self.emitir_hasta_tarifa(dict(self.PDE, Valor=valor)), self.log())
            self.assertEqual(self.estado()['rate'], self.CORTESIA)
            self.assertEqual(self.estado()['rateIndice'], 2, valor)   # la 1.ª de las dos
            self.assertIn("2 tarifas iguales", self.auto.aviso_fila)
            self.assertIn("#2", self.auto.aviso_fila)
            self.assertIn("2 tarifas iguales", self.log())
            self.assertIn("(la #1 de 2 iguales)", self.log())
            self.assertEqual(self.auto._resultado_ok(), f"Procesado - {self.auto.aviso_fila}")

    def test_la_planilla_puede_pedir_la_segunda(self):
        fila = dict(self.PDE, Valor=self.CORTESIA + ' #2')
        self.assertTrue(self.emitir_hasta_tarifa(fila), self.log())
        self.assertEqual(self.estado()['rate'], self.CORTESIA)
        self.assertEqual(self.estado()['rateIndice'], 3)
        self.assertIsNone(self.auto.aviso_fila)   # la eligió la planilla: sin aviso
        self.assertEqual(self.auto._resultado_ok(), 'Procesado')
        self.assertIn("(la #2 de 2 iguales)", self.log())

    def test_la_planilla_puede_pedir_la_primera_sin_aviso(self):
        fila = dict(self.PDE, Valor=self.CORTESIA + ' #1')
        self.assertTrue(self.emitir_hasta_tarifa(fila), self.log())
        self.assertEqual(self.estado()['rateIndice'], 2)
        self.assertIsNone(self.auto.aviso_fila)

    def test_pedir_una_que_no_existe_falla(self):
        fila = dict(self.PDE, Valor=self.CORTESIA + ' #3')
        self.assertFalse(self.emitir_hasta_tarifa(fila))
        self.assertIn("no existe la #3", self.auto.ultimo_error)
        self.assertIsNone(self.estado()['rate'])

    def test_las_buena_de_distinto_precio_siguen_siendo_ambiguas(self):
        for valor in ('Buena', 'Buena #2'):
            self.assertFalse(self.emitir_hasta_tarifa(dict(self.PDE, Valor=valor)), valor)
            self.assertIn("ambigua", self.auto.ultimo_error)
            self.assertIsNone(self.estado()['rate'])

    def test_las_otras_tarifas_de_general_no_cambian(self):
        for valor, indice in (('Buena - $ 280.000,00 + $ 28.000,00', 0),
                              ('Buena - $ 240.000,00 + $ 24.000,00', 1),
                              ('Buena - $ 0,00 + $ 0,00', 4)):
            self.auto.aviso_fila = None
            self.assertTrue(self.emitir_hasta_tarifa(dict(self.PDE, Valor=valor)), self.log())
            self.assertEqual(self.estado()['rateIndice'], indice)
            self.assertIsNone(self.auto.aviso_fila)

    def test_si_en_el_lote_desaparece_una_de_las_iguales_no_sigue_con_la_otra(self):
        # Fila 1: hay dos, usa la primera. Fila 2: el POS ya muestra una sola
        # (se agotó la primera): "la primera" ahora es OTRA tarifa.
        fila = dict(self.PDE, Valor=self.CORTESIA)
        self.assertTrue(self.emitir_hasta_tarifa(fila), self.log())
        self.assertFalse(self.emitir_hasta_tarifa(fila, quitar='General:2'))
        self.assertIn("mostraba 2 tarifas", self.auto.ultimo_error)
        self.assertIn("ahora muestra 1", self.auto.ultimo_error)
        self.assertIsNone(self.estado()['rate'])
        self.assertFalse(self.auto.fallo_de_pagina)
        # Al volver a iniciar el proceso (lote nuevo) sigue con la que queda
        self.auto.tarifas_iguales_vistas = {}
        self.auto.aviso_fila = None
        self.assertTrue(self.emitir_hasta_tarifa(fila, quitar='General:2'), self.log())
        self.assertEqual(self.estado()['rate'], self.CORTESIA)
        self.assertIsNone(self.auto.aviso_fila)

    def test_template_lista_la_segunda_como_numeral_2(self):
        self.abrir(evento='pde')
        opciones = self.auto.extract_event_options()
        self.assertIsNotNone(opciones, self.log())
        self.assertEqual(opciones['sectores'], ['General', 'Vip Buena'])
        self.assertEqual(opciones['valores'], [
            'Buena - $ 280.000,00 + $ 28.000,00', 'Buena - $ 240.000,00 + $ 24.000,00',
            'Cortesía - $ 0,00 + $ 0,00', 'Cortesía - $ 0,00 + $ 0,00 #2',
            'Buena - $ 0,00 + $ 0,00', 'Buena - $ 340.000,00 + $ 34.000,00'])


class TestCantidadInnominados(ConChrome):
    def test_v115_mostraba_el_numero_pero_la_cantidad_real_seguia_en_1(self):
        self.abrir()
        campo = self.driver.find_element(By.ID, 'items.0.quantity')
        # Lo que hacía v1.1.5:
        self.driver.execute_script("arguments[0].value = '3';", campo)
        self.driver.execute_script(
            "arguments[0].dispatchEvent(new Event('input', { bubbles: true }));", campo)
        self.assertEqual(campo.get_attribute('value'), '3')   # "✓ Cantidad ingresada"...
        self.assertEqual(self.estado()['quantity'], 1)        # ...pero iba a emitir 1

    def test_la_cantidad_queda_en_el_pos(self):
        self.abrir()
        self.assertTrue(self.auto._poner_cantidad(3), self.log())
        self.assertEqual(self.estado()['quantity'], 3)

    def test_cantidad_de_la_planilla_como_texto_o_numero(self):
        for valor in ('2', 2, ' 2 '):
            self.abrir()
            self.assertTrue(self.auto._poner_cantidad(valor), repr(valor))
            self.assertEqual(self.estado()['quantity'], 2)

    def test_si_el_pos_recorta_la_cantidad_la_fila_falla(self):
        self.abrir()
        self.assertFalse(self.auto._poner_cantidad(50))
        self.assertIn("Se pidió cantidad 50 y el POS quedó en '6'", self.auto.ultimo_error)

    def test_pos_viejo(self):
        self.abrir(pos='viejo')
        self.assertTrue(self.auto._poner_cantidad(4), self.log())
        self.assertEqual(self.estado()['quantity'], 4)


class TestPosViejo(ConChrome):
    """El arreglo no rompe contra el DOM anterior (por si vuelven atrás)."""

    def test_funcion_sector_y_tarifa(self):
        self.abrir(pos='viejo')
        self.assertTrue(self.auto._seleccionar_funcion(FILA), self.log())
        self.assertTrue(self.auto._seleccionar_sector_y_tarifa(FILA), self.log())
        self.assertEqual(self.estado()['sector'], 'General')
        self.assertEqual(self.estado()['rate'], CORTESIA_POS)


class TestPaginaInesperada(ConChrome):
    """Si el POS muestra otra cosa, la fila falla diciendo qué había."""

    def test_evento_con_calendario_no_abre_el_sector_como_si_fuera_funcion(self):
        self.abrir(flujo='calendario')
        self.assertFalse(self.auto._seleccionar_funcion(FILA))
        self.assertIn("No se encontró el selector de Función", self.auto.ultimo_error)
        self.assertTrue(self.auto.fallo_de_pagina)
        self.assertIsNone(self.estado()['sector'])

    def test_evento_con_mapa_dice_que_falta_el_sector(self):
        self.abrir(flujo='mapa')
        self.assertTrue(self.auto._seleccionar_funcion(FILA), self.log())
        self.assertFalse(self.auto._seleccionar_sector_y_tarifa(FILA))
        self.assertIn("No se encontró el selector de Sector", self.auto.ultimo_error)
        self.assertTrue(self.auto.fallo_de_pagina)

    def test_guarda_captura_html_y_resumen_y_lo_dice_en_el_log(self):
        self.abrir(flujo='mapa')
        self.auto.current_row = 7
        self.auto._seleccionar_funcion(FILA)
        self.auto._seleccionar_sector_y_tarifa(FILA)
        carpeta = os.path.join(os.environ['HOME'], 'TicketeraBuena-diagnostico')
        for ext in ('png', 'html', 'json'):
            self.assertEqual(len(glob.glob(os.path.join(carpeta, f'*-Sector.{ext}'))), 1, ext)
        with open(glob.glob(os.path.join(carpeta, '*-Sector.json'))[0], encoding='utf-8') as f:
            resumen = json.load(f)
        self.assertEqual(resumen['fila'], 7)
        self.assertIn('flujo=mapa', resumen['url'])
        self.assertEqual([d['id'] for d in resumen['desplegables']], ['items.0.show'])
        self.assertIn('Función', resumen['etiquetas'])
        registro = self.log()
        self.assertIn('URL: file://', registro)
        self.assertIn("items.0.show='5/1/2027, 7:00", registro)
        self.assertIn('TicketeraBuena-diagnostico', registro)

    def test_no_llena_el_disco_si_fallan_todas_las_filas(self):
        self.abrir(flujo='calendario')
        self.driver.implicitly_wait(0)
        try:
            for _ in range(main.TicketAutomation.MAX_DIAGNOSTICOS + 3):
                self.auto._guardar_diagnostico('Función')
        finally:
            self.driver.implicitly_wait(5)
        carpeta = os.path.join(os.environ['HOME'], 'TicketeraBuena-diagnostico')
        self.assertLessEqual(len(glob.glob(os.path.join(carpeta, '*.png'))),
                             main.TicketAutomation.MAX_DIAGNOSTICOS)


NOMINADA = dict(FILA, Nombre='Ana', Apellido='Pérez', DNI='30.111.222', Tipo='DNI',
                Mail='ana@example.com')
INNOMINADA = dict(FILA, Cantidad=3, Mail='puerta@example.com')


class ConVenta(ConChrome):
    """La fila entera (emitir_ticket_*) contra la maqueta: tickets, asistentes,
    solicitante, entrega, reserva, forma de pago y resumen de compra."""

    def abrir(self, **params):
        super().abrir(**params)
        # Las compras de la maqueta sobreviven a una recarga: empezar sin ninguna
        self.driver.execute_script("sessionStorage.clear(); window.compras.length = 0;")
        # Recargar la página de venta = volver a abrir la misma maqueta
        url = self.driver.current_url
        self.auto._url_venta = lambda: url

    def compras(self):
        """Lo que quedó "en el servidor": cada reserva y si se pagó."""
        return self.driver.execute_script('return window.compras')

    def llegar_al_pago(self):
        """Lleva la maqueta a mano hasta la pantalla "Forma de pago"."""
        self.assertTrue(self.auto._seleccionar_funcion(FILA))
        self.assertTrue(self.auto._seleccionar_sector_y_tarifa(FILA))
        self.assertIsNotNone(self.auto._continuar())
        for por, que in (
                (By.XPATH, "//button[@type='submit' and contains(., 'Omitir')]"),
                (By.XPATH, "//button[contains(., 'Quentro')]"),
                (By.XPATH, "//button[contains(., 'Enviar por email')]"),
                (By.ID, 'email'),
                (By.XPATH, "//button[@type='submit' and contains(., 'Continuar')]"),
                (By.XPATH, "//div[contains(@class, 'border-t')]//button[contains(., 'Omitir')]"),
                (By.XPATH, "//button[contains(., 'Reservar entradas')]")):
            elemento = self.driver.find_element(por, que)
            if que == 'email':
                elemento.send_keys('a@example.com')
            else:
                elemento.click()
        self.assertTrue(self.auto._esperar_venta(lambda e: e['pago'], timeout=5)['pago'])

    def diagnosticos(self, etiqueta):
        carpeta = os.path.join(os.environ['HOME'], 'TicketeraBuena-diagnostico')
        return sorted(glob.glob(os.path.join(carpeta, f'*-{etiqueta}.*')))


class TestPagoConCortesia(ConVenta):
    """El paso que falló el 1/1/2027 con la v1.1.8."""

    def test_v118_buscaba_las_formas_de_pago_como_div(self):
        self.abrir()
        self.llegar_al_pago()
        self.driver.implicitly_wait(0)
        try:
            # Lo que buscaba la v1.1.8: no está, y "Pagar" no se puede clickear
            self.assertEqual(self.driver.find_elements(
                By.XPATH, "//div[@role='radiogroup']//p[text()='Cortesía']/ancestor::div[@role='radio']"), [])
            self.assertFalse(self.driver.find_element(
                By.XPATH, "//button[@type='submit' and contains(., 'Pagar')]").is_enabled())
            # Lo que hay: un <span role="radio"> por forma de pago
            formas = self.driver.find_elements(By.XPATH, seleccion.XPATH_FORMAS_DE_PAGO)
        finally:
            self.driver.implicitly_wait(5)
        self.assertEqual({f.tag_name for f in formas}, {'span'})
        self.assertIn('Cortesía', [f.text for f in formas])

    def test_nominada_emite_y_devuelve_el_numero_del_resumen(self):
        self.abrir()
        self.assertEqual(self.auto.emitir_ticket_completo(NOMINADA, 2), '#5001', self.log())
        compra = self.compras()[0]
        self.assertEqual(compra['estado'], 'APPROVED')
        self.assertEqual(compra['formaDePago'], 'Cortesía')
        self.assertEqual(compra['sector'], 'General')
        self.assertEqual(compra['rate'], CORTESIA_POS)
        self.assertEqual(compra['email'], 'ana@example.com')
        self.assertEqual(compra['holders'], [{
            'firstName': 'Ana', 'lastName': 'Pérez', 'documentType': 'DNI', 'documentNumber': '30111222'}])
        self.assertIsNone(self.auto.ultimo_error)
        self.assertNotIn('intentando continuar', self.log())
        # "Realizar otra venta": la página queda con el formulario vacío
        self.assertIsNone(self.auto._venta_a_medias())
        self.assertTrue(self.auto._estado_venta()['tickets'])

    def test_innominada_emite_con_la_cantidad_de_la_planilla(self):
        self.abrir()
        self.assertEqual(self.auto.emitir_ticket_innominado(INNOMINADA, 2), '#5001', self.log())
        compra = self.compras()[0]
        self.assertEqual((compra['estado'], compra['formaDePago'], compra['quantity']),
                         ('APPROVED', 'Cortesía', 3))
        self.assertIsNone(compra['holders'])

    def test_dos_filas_seguidas(self):
        self.abrir()
        self.assertEqual(self.auto.emitir_ticket_completo(NOMINADA, 2), '#5001', self.log())
        self.assertEqual(self.auto.emitir_ticket_completo(
            dict(NOMINADA, Sector='Vip Buena', Nombre='Luz'), 3), '#5002', self.log())
        self.assertEqual([(c['sector'], c['estado']) for c in self.compras()],
                         [('General', 'APPROVED'), ('Vip Buena', 'APPROVED')])

    def test_resumen_que_tarda(self):
        self.abrir(pago='lento')
        self.assertEqual(self.auto.emitir_ticket_innominado(INNOMINADA, 2), '#5001', self.log())

    def test_forma_de_pago_con_el_marcado_anterior(self):
        self.abrir(pago='div')
        self.assertEqual(self.auto.emitir_ticket_innominado(INNOMINADA, 2), '#5001', self.log())

    def test_gateway_con_otro_nombre_que_contiene_cortesia(self):
        self.abrir(pago='otro_nombre')
        self.assertEqual(self.auto.emitir_ticket_innominado(INNOMINADA, 2), '#5001', self.log())
        self.assertEqual(self.compras()[0]['formaDePago'], 'Cortesía Buena')

    def test_el_numero_del_encabezado_no_es_un_ticket(self):
        # Durante el pago el encabezado ya dice "Compra: #5001"
        self.abrir(pago='colgado')
        esperar = self.auto._esperar_venta
        self.auto._esperar_venta = lambda listo, timeout: esperar(listo, min(timeout, 2))
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        self.assertIn("no mostró el resumen de compra", self.auto.ultimo_error)
        self.assertIn("(compra #5001)", self.auto.ultimo_error)
        self.assertIn("ANTES de reintentar", self.auto.ultimo_error)
        self.assertTrue(self.auto.cortar_lote)
        self.assertEqual(self.estado().get('clicksPagar'), None)  # la página ya se recargó
        self.assertEqual([c['estado'] for c in self.compras()], ['RESERVED'])
        self.assertEqual(len(self.diagnosticos('Pagar-sin-resumen')), 3)


class TestPagoQueFalla(ConVenta):
    """Si un paso del pago no está, la fila falla AHÍ, con el diagnóstico de
    esa pantalla, y no sigue "intentando continuar"."""

    def test_sin_cortesia_no_paga_con_otra_forma(self):
        self.abrir(pago='sin_cortesia')
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        self.assertIn("no ofrece la forma de pago 'Cortesía'", self.auto.ultimo_error)
        self.assertIn("Ofrece: Débito, Crédito, Efectivo, Transferencia bancaria", self.auto.ultimo_error)
        self.assertIn("La reserva #5001 quedó sin pagar", self.auto.ultimo_error)
        self.assertTrue(self.auto.cortar_lote)
        self.assertTrue(self.auto.fallo_de_pagina)
        # Quedó reservada y sin pagar: no se eligió ninguna otra forma
        self.assertEqual([(c['estado'], c['formaDePago']) for c in self.compras()], [('RESERVED', None)])
        # La página ya se recargó para la fila siguiente: no quedó la de pago
        self.assertIsNone(self.auto._venta_a_medias())

    def test_el_diagnostico_es_de_la_pantalla_de_pago(self):
        self.abrir(pago='sin_cortesia')
        self.auto.emitir_ticket_innominado(INNOMINADA, 2)
        archivos = self.diagnosticos('Forma-de-pago')
        self.assertEqual([os.path.splitext(a)[1] for a in archivos], ['.html', '.json', '.png'])
        with open(archivos[1], encoding='utf-8') as f:
            resumen = json.load(f)
        self.assertEqual(resumen['formas_de_pago'],
                         ['Débito <span>', 'Crédito <span>', 'Efectivo <span>', 'Transferencia bancaria <span>'])
        self.assertIn('Pagar [deshabilitado]', resumen['botones'])
        self.assertIn('Forma de pago', resumen['titulos'])
        self.assertIn('Compra: #5001', resumen['titulos'])
        with open(archivos[0], encoding='utf-8') as f:
            self.assertIn('role="radiogroup"', f.read())

    def test_cortesia_deshabilitada(self):
        self.abrir(pago='deshabilitada')
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        self.assertIn("'Cortesía' está deshabilitada", self.auto.ultimo_error)
        self.assertTrue(self.auto.cortar_lote)

    def test_pago_rechazado_dice_lo_que_contesto_el_pos(self):
        self.abrir(pago='rechazado')
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        self.assertIn("El POS no aceptó el pago: El pago fue rechazado", self.auto.ultimo_error)
        self.assertIn("La reserva #5001 quedó sin pagar", self.auto.ultimo_error)
        # Es de esta compra: no corta el lote
        self.assertFalse(self.auto.cortar_lote)
        self.assertFalse(self.auto.fallo_de_pagina)
        self.assertEqual(len(self.diagnosticos('Pago-rechazado')), 3)

    def test_sin_cupo_al_reservar(self):
        self.abrir(reserva='sin_cupo')
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        self.assertEqual(self.auto.ultimo_error,
                         "Error - El POS no reservó las entradas: No hay asientos disponibles")
        self.assertFalse(self.auto.cortar_lote)
        self.assertEqual(self.compras(), [])

    def test_dni_duplicado_al_reservar(self):
        self.abrir(reserva='dni_duplicado')
        self.assertEqual(self.auto.emitir_ticket_completo(NOMINADA, 2), 'ERROR_DNI_DUPLICADO')
        self.assertIsNone(self.auto._venta_a_medias())

    def test_continuar_que_no_avanza(self):
        self.abrir(continuar='no_avanza')
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        self.assertEqual(self.auto.ultimo_error,
                         "Error - El POS no avanzó después de 'Continuar': Supera el límite máximo")

    def test_sin_mail_falla_en_reservar_y_dice_donde_quedo(self):
        self.abrir()
        self.assertIsNone(self.auto.emitir_ticket_innominado(dict(INNOMINADA, Mail=''), 2))
        self.assertIn("No apareció el botón 'Reservar entradas'", self.auto.ultimo_error)
        self.assertIn("Distribución", self.auto.ultimo_error)
        self.assertEqual(self.compras(), [])


class TestLaFilaSiguienteArrancaLimpia(ConVenta):
    """1/1/2027: la fila 3 encontró la pantalla "Forma de pago" de la fila 2 y
    falló con "No se encontró el selector de Función"."""

    def test_despues_de_un_pago_fallido_se_recarga_la_venta(self):
        self.abrir(pago='sin_cortesia')
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        estado = self.auto._estado_venta()
        self.assertFalse(estado['pago'])
        self.assertTrue(estado['tickets'])

    def test_si_la_pagina_quedo_en_el_pago_la_fila_siguiente_la_recarga(self):
        # Como si la recarga de la fila anterior no hubiera ocurrido
        self.abrir()
        self.llegar_al_pago()
        self.assertEqual(self.auto._venta_a_medias(), "la pantalla 'Forma de pago' de la reserva #5001")

        self.registro.clear()
        self.assertEqual(self.auto.emitir_ticket_innominado(INNOMINADA, 3), '#5002', self.log())
        self.assertIn("se vuelve a cargar para empezar de cero", self.log())
        # La reserva de antes sigue tomada y sin pagar; la fila emitió la suya
        self.assertEqual([(c['id'], c['estado']) for c in self.compras()],
                         [(5001, 'RESERVED'), (5002, 'APPROVED')])

    def test_si_no_se_puede_volver_al_formulario_la_fila_falla_sin_tocar_nada(self):
        self.abrir()
        self.auto.venta_limpia = False
        self.auto._url_venta = lambda: None  # no hay cómo recargar
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        self.assertIn("No se pudo volver al formulario de venta vacío", self.auto.ultimo_error)
        self.assertEqual(self.estado()['clicksContinuar'], 0)


class TestAsistentes(ConVenta):
    """Que el POS pida asistentes depende de la tarifa."""

    def test_nominada_con_tarifa_que_no_pide_asistentes_no_se_emite_sin_nombre(self):
        # PDE, 1/1/2027: la primera "Cortesía" de General no pidió asistentes
        # y la v1.1.8 siguió de largo.
        self.abrir(evento='pde', sin_asistentes='General:2')
        self.assertIsNone(self.auto.emitir_ticket_completo(NOMINADA, 2))
        self.assertIn("no pide asistentes en el POS", self.auto.ultimo_error)
        self.assertIn("terminá el Valor con #2", self.auto.ultimo_error)
        self.assertFalse(self.auto.cortar_lote)
        self.assertFalse(self.auto.fallo_de_pagina)
        self.assertEqual(len(self.diagnosticos('Sin-asistentes')), 3)
        self.assertIsNone(self.auto._venta_a_medias())

    def test_la_otra_cortesia_identica_si_los_pide(self):
        self.abrir(evento='pde', sin_asistentes='General:2')
        fila = dict(NOMINADA, Valor='Cortesía - $ 0,00 + $ 0,00 #2')
        self.assertEqual(self.auto.emitir_ticket_completo(fila, 2), '#5001', self.log())
        compra = self.compras()[0]
        self.assertEqual(compra['rateIndice'], 3)
        self.assertEqual(compra['holders'][0]['firstName'], 'Ana')

    def test_asistentes_obligatorios_el_formulario_ya_viene_abierto(self):
        self.abrir(asistentes='obligatorio')
        self.assertEqual(self.auto.emitir_ticket_completo(NOMINADA, 2), '#5001', self.log())
        self.assertEqual(self.compras()[0]['holders'][0]['documentNumber'], '30111222')

    def test_innominada_con_asistentes_obligatorios_falla_antes_de_reservar(self):
        self.abrir(asistentes='obligatorio')
        self.assertIsNone(self.auto.emitir_ticket_innominado(INNOMINADA, 2))
        self.assertIn("exige cargar asistentes", self.auto.ultimo_error)
        self.assertEqual(self.compras(), [])

    def test_innominada_con_tarifa_sin_asistentes(self):
        self.abrir(asistentes='no')
        self.assertEqual(self.auto.emitir_ticket_innominado(INNOMINADA, 2), '#5001', self.log())

    def test_evento_de_uruguay_no_acepta_dni(self):
        self.abrir(pais='uy')
        self.assertIsNone(self.auto.emitir_ticket_completo(NOMINADA, 2))
        self.assertEqual(
            self.auto.ultimo_error,
            "Error - Este evento no acepta el tipo de documento 'DNI': el POS ofrece CI, Pasaporte, "
            "Otro. Corregí la columna 'Tipo' de la fila")
        self.assertEqual(self.compras(), [])

    def test_evento_de_uruguay_con_ci(self):
        self.abrir(pais='uy')
        self.assertEqual(self.auto.emitir_ticket_completo(dict(NOMINADA, Tipo='CI'), 2), '#5001', self.log())
        self.assertEqual(self.compras()[0]['holders'][0]['documentType'], 'CI')

    def test_el_pos_no_acepta_los_datos_del_asistente(self):
        self.abrir(guardar='invalido')
        self.assertIsNone(self.auto.emitir_ticket_completo(NOMINADA, 2))
        self.assertEqual(self.auto.ultimo_error,
                         "Error - El POS no aceptó los datos del asistente: formato inválido")
        self.assertEqual(self.compras(), [])


if __name__ == '__main__':
    unittest.main()
