"""
BuenaLive automation main application with GUI and headless ticket purchasing.

This module provides the core automation engine for BuenaLive ticket purchasing
with a Tkinter-based GUI interface. Integrates web automation, credential management,
and Google Sheets tracking for comprehensive ticket automation.

Key classes:
    - TicketAutomation: Core automation engine with Selenium WebDriver
    - AutomationGUI: Tkinter-based user interface with credential management

Key features:
    - Web automation for ticket detection and purchasing
    - Secure credential management with automatic encryption
    - Google Sheets integration for purchase tracking
    - Both GUI and headless operation modes
    - Real-time logging and status monitoring

Integration points:
    - Uses CredentialManager for secure credential storage
    - Connects to Google Sheets via gspread for data logging
    - Controls Chrome WebDriver for web automation

See Also:
    - credential_manager.py: Secure credential handling
    - credentials.json: Google Sheets API service account
"""
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import threading
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import (TimeoutException, NoSuchElementException,
                                        StaleElementReferenceException)
from webdriver_manager.chrome import ChromeDriverManager
import gspread
from google.oauth2.service_account import Credentials
import time
import os
from datetime import datetime
import sys
import re
import json
from credential_manager import CredentialManager
import seleccion
from version import __version__
import updater

# Fix for PyInstaller --noconsole mode on Windows
# When packaged as a windowed app, sys.stdout/stderr are None or broken handles,
# causing ChromeDriver to crash. Also force UTF-8 encoding for Unicode characters.

def _ensure_safe_stream(stream, mode="w"):
    """Test if a stream is functional; return devnull if not."""
    if stream is None:
        return open(os.devnull, mode, encoding="utf-8")
    try:
        # Test that the stream actually works (handles broken pipes on Windows)
        if hasattr(stream, 'write') and mode == "w":
            stream.write("")
            if hasattr(stream, 'flush'):
                stream.flush()
        return stream
    except (OSError, ValueError, AttributeError):
        return open(os.devnull, mode, encoding="utf-8")

sys.stdout = _ensure_safe_stream(sys.stdout, "w")
sys.stderr = _ensure_safe_stream(sys.stderr, "w")
sys.stdin = _ensure_safe_stream(sys.stdin, "r")

# Force UTF-8 encoding on Windows to handle Unicode characters in logs
if sys.platform == 'win32':
    import io
    for _stream_name in ('stdout', 'stderr'):
        _stream = getattr(sys, _stream_name)
        # Skip devnull streams (already UTF-8)
        if _stream and _stream.name != os.devnull and hasattr(_stream, 'reconfigure'):
            try:
                _stream.reconfigure(encoding='utf-8', errors='replace')
            except (AttributeError, ValueError, OSError):
                try:
                    if hasattr(_stream, 'buffer'):
                        setattr(sys, _stream_name,
                                io.TextIOWrapper(_stream.buffer, encoding='utf-8', errors='replace'))
                except (AttributeError, OSError):
                    pass

class PaginaInesperada(Exception):
    """La página de venta no tiene lo que la ticketera espera encontrar (falta
    un desplegable, no abre, está deshabilitado). No es un error de la fila:
    es el POS, y le va a pasar igual a todas las filas."""


class TicketAutomation:
    def __init__(self, headless_mode=True):
        self.driver = None
        self.sheet = None
        self.gspread_client = None
        # Get correct path for credentials.json (works in both dev and packaged .exe)
        if getattr(sys, 'frozen', False):
            # Running as compiled executable - use PyInstaller's temp folder
            bundle_dir = sys._MEIPASS
            self.credentials_file = os.path.join(bundle_dir, 'credentials.json')
        else:
            # Running in development - use current directory
            self.credentials_file = "credentials.json"
        self.log_text = None
        self.selected_event = None
        self.current_row = None
        self.headless_mode = headless_mode  # Configuración para producción
        self.ultimo_error = None  # Motivo legible de la última fila fallida
        self.fallo_de_pagina = False  # La última fila falló por PaginaInesperada
        self.aviso_fila = None  # Aviso de la fila emitida, para sumar a 'Resultado'
        # (sector, tarifa) -> cuántas tarifas con ese mismo texto mostró el POS
        # la primera vez en este lote. Ver _seleccionar_sector_y_tarifa.
        self.tarifas_iguales_vistas = {}
        self.diagnosticos_guardados = 0
        
    def setup_driver(self):
        """Configura el driver de Chrome con optimizaciones de performance"""
        chrome_options = Options()

        # Opciones críticas de compatibilidad (especialmente para Mac)
        chrome_options.add_argument('--no-sandbox')
        chrome_options.add_argument('--disable-dev-shm-usage')
        chrome_options.add_argument('--disable-gpu')
        chrome_options.add_argument('--disable-software-rasterizer')

        # Prevenir crashes en Mac
        chrome_options.add_argument('--disable-blink-features=AutomationControlled')
        chrome_options.add_argument('--disable-infobars')
        chrome_options.add_argument('--enable-unsafe-swiftshader')

        # User agent matching the current platform to avoid bot detection
        if sys.platform == 'win32':
            ua = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        elif sys.platform == 'linux':
            ua = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        else:
            ua = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        chrome_options.add_argument(f'--user-agent={ua}')

        # Configuración headless mode
        if self.headless_mode:
            chrome_options.add_argument('--headless=new')  # Usar nuevo headless mode
            chrome_options.add_argument('--window-size=1920,1080')

        # Optimizaciones de performance para procesamiento masivo
        chrome_options.add_argument('--disable-extensions')
        chrome_options.add_argument('--disable-plugins')
        chrome_options.add_argument('--disable-images')
        chrome_options.add_argument('--disable-javascript-harmony-shipping')
        chrome_options.add_argument('--disable-background-timer-throttling')
        chrome_options.add_argument('--disable-renderer-backgrounding')
        chrome_options.add_argument('--disable-backgrounding-occluded-windows')
        chrome_options.add_argument('--disable-client-side-phishing-detection')
        chrome_options.add_argument('--disable-default-apps')
        chrome_options.add_argument('--no-first-run')
        chrome_options.add_argument('--disable-ipc-flooding-protection')
        chrome_options.add_argument('--memory-pressure-off')

        # Configuraciones experimentales para estabilidad
        chrome_options.add_experimental_option('excludeSwitches', ['enable-logging', 'enable-automation'])
        chrome_options.add_experimental_option('useAutomationExtension', False)

        try:
            self.log("Configurando ChromeDriver...")

            # Windows-specific: creation_flags to prevent ChromeDriver console window
            # 0x08000000 = CREATE_NO_WINDOW flag for subprocess creation
            service_kwargs = {}
            if sys.platform == 'win32':
                service_kwargs['popen_kw'] = {"creation_flags": 0x08000000}

            # Platform-specific ChromeDriver setup
            driver_path = None
            import subprocess as sp
            import shutil

            if sys.platform == 'darwin':
                # Mac: Solución para el error de código -9 (macOS bloqueando ChromeDriver)
                # SOLUCIÓN 1: Intentar usar ChromeDriver de Homebrew (recomendado)
                try:
                    result = sp.run(['which', 'chromedriver'], capture_output=True, text=True, check=False)
                    if result.returncode == 0 and result.stdout.strip():
                        homebrew_path = result.stdout.strip()
                        self.log(f"✓ ChromeDriver encontrado en Homebrew: {homebrew_path}")
                        driver_path = homebrew_path
                    else:
                        self.log("⚠ ChromeDriver no está instalado vía Homebrew")
                        self.log("SOLUCIÓN RECOMENDADA:")
                        self.log("  1. Instalar: brew install --cask chromedriver")
                        self.log("  2. Permitir ejecución: xattr -d com.apple.quarantine $(which chromedriver)")
                except Exception as e:
                    self.log(f"No se pudo verificar Homebrew: {e}")

                # SOLUCIÓN 2: Si no está en Homebrew, eliminar cache corrupto de webdriver-manager
                if not driver_path:
                    wdm_cache = os.path.expanduser("~/.wdm")
                    if os.path.exists(wdm_cache):
                        self.log("Eliminando cache corrupto de webdriver-manager...")
                        try:
                            shutil.rmtree(wdm_cache)
                            self.log("✓ Cache eliminado")
                        except Exception as e:
                            self.log(f"⚠ No se pudo eliminar cache: {e}")

            elif sys.platform == 'win32':
                # Windows: Check PATH, kill stale processes, clean cache
                # 1. Check if chromedriver is already in PATH
                chromedriver_in_path = shutil.which('chromedriver')
                if chromedriver_in_path:
                    self.log(f"✓ ChromeDriver encontrado en PATH: {chromedriver_in_path}")
                    driver_path = chromedriver_in_path

                # 2. Kill stale chromedriver processes before cache cleanup
                if not driver_path:
                    try:
                        sp.run(['taskkill', '/F', '/IM', 'chromedriver.exe'],
                               capture_output=True, check=False)
                    except Exception:
                        pass

                    # 3. Clean webdriver-manager cache (same as macOS)
                    wdm_cache = os.path.expanduser("~/.wdm")
                    if os.path.exists(wdm_cache):
                        self.log("Limpiando cache de webdriver-manager...")
                        try:
                            shutil.rmtree(wdm_cache)
                            self.log("✓ Cache limpiado")
                        except Exception as e:
                            self.log(f"⚠ No se pudo limpiar cache: {e}")

            # If no platform-specific path found, use webdriver-manager
            if not driver_path:
                self.log("Descargando ChromeDriver compatible con webdriver-manager...")
                try:
                    driver_path = ChromeDriverManager().install()
                    self.log(f"✓ ChromeDriver descargado: {driver_path}")

                    # Mac: Intentar remover cuarentena agresivamente
                    if sys.platform == 'darwin':
                        try:
                            wdm_root = os.path.expanduser("~/.wdm")
                            self.log("Removiendo atributos de seguridad de macOS...")
                            sp.run(['xattr', '-r', '-d', 'com.apple.quarantine', wdm_root],
                                   capture_output=True, check=False)
                            os.chmod(driver_path, 0o755)
                            sp.run(['codesign', '--force', '--deep', '--sign', '-', driver_path],
                                   capture_output=True, check=False)
                            self.log("✓ Permisos configurados")
                        except Exception as perm_error:
                            self.log(f"⚠ Error configurando permisos: {perm_error}")

                    # Windows: warn if chromedriver was likely deleted by antivirus
                    if sys.platform == 'win32' and not os.path.exists(driver_path):
                        self.log("⚠ ChromeDriver descargado pero no se encuentra en disco")
                        self.log("  Es posible que tu antivirus lo haya eliminado.")
                        self.log("  Agregá una excepción para ~/.wdm en tu antivirus y reintentá.")

                except Exception as wdm_error:
                    self.log(f"✗ Error con webdriver-manager: {wdm_error}")
                    if sys.platform == 'darwin':
                        self.log("Por favor, instala ChromeDriver con Homebrew:")
                        self.log("  brew install --cask chromedriver")
                    else:
                        self.log("Asegurate de tener Google Chrome instalado")
                    driver_path = None

            # Crear servicio con el driver encontrado
            try:
                if driver_path:
                    service = Service(driver_path, **service_kwargs)
                else:
                    # Último intento: usar chromedriver en PATH
                    self.log("Intentando usar chromedriver desde PATH del sistema...")
                    service = Service(**service_kwargs)
            except Exception as service_error:
                self.log(f"✗ Error creando servicio: {service_error}")
                self.log("")
                self.log("SOLUCIÓN DEFINITIVA:")
                self.log("Ejecuta estos comandos en tu terminal:")
                self.log("  brew install --cask chromedriver")
                self.log("  xattr -d com.apple.quarantine $(which chromedriver)")
                raise

            # Crear driver con el servicio configurado
            self.log("Iniciando Chrome con Selenium...")
            self.driver = webdriver.Chrome(service=service, options=chrome_options)
            self.log("✓ ChromeDriver configurado correctamente")

            # Configurar timeouts
            self.driver.set_page_load_timeout(30)
            self.driver.implicitly_wait(5)

            self.log("✓ Driver configurado correctamente")
            return True
        except Exception as e:
            self.log(f"✗ Error configurando driver: {str(e)}")
            import traceback
            self.log(f"Detalle: {traceback.format_exc()}")
            return False

    def _navigate_to_sale_page(self):
        """Abre la página de emisión del evento elegido y espera el formulario.

        Devuelve True si el formulario (sus desplegables) apareció; False si no
        hay evento, la navegación falló o la página no mostró el formulario.
        """
        if not self.selected_event:
            self.log("⚠ No hay evento seleccionado para navegar")
            return False
        try:
            self.driver.get(f"https://pos.buenalive.com/events/{self.selected_event['id']}/sale")
        except Exception as e:
            self.log(f"⚠ Error navegando a página de emisión: {str(e)[:120]}")
            return False
        try:
            WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.XPATH, seleccion.XPATH_BOTON_DESPLEGABLE)))
            return True
        except TimeoutException:
            self.log("⚠ La página de emisión no mostró el formulario (ningún desplegable a los 10 s)")
            return False
        except Exception as e:
            self.log(f"⚠ Error esperando la página de emisión: {str(e)[:120]}")
            return False

    def extract_event_options(self):
        """Extract all dropdown values from the current event's sale page.

        Must be called after navigating to the event's /sale page.
        Handles cascading dropdowns: Sector is disabled until Función is selected,
        and Tarifa is disabled until Sector is selected.

        Returns:
            dict with keys 'funciones', 'sectores', 'valores', 'tipos_documento',
            each containing a list of strings (exact dropdown option texts).
            Returns None if extraction fails.
        """
        options = {
            'funciones': [],
            'sectores': [],
            'valores': [],
            'tipos_documento': ['DNI', 'CI', 'Pasaporte', 'Otro'],
        }

        def limpio(texto):
            # Espacios duros/angostos del POS -> espacio común: es lo que va a la planilla
            return re.sub(r'\s+', ' ', texto).strip()

        try:
            self.log("Extrayendo opciones del evento...")

            # --- 1. Funciones: abrir, leer y elegir la primera (habilita Sector) ---
            opciones, textos = self._abrir_desplegable('Función', seleccion.CAMPO_FUNCION, timeout=10)
            options['funciones'] = [limpio(t) for t in textos]
            self.log(f"  Funciones: {options['funciones']}")
            self._click_completo(opciones[0])
            time.sleep(1)

            # --- 2. Sectores, y 3. las tarifas de cada uno (elegir sector habilita Tarifa) ---
            i = 0
            while True:
                opciones, textos = self._abrir_desplegable('Sector', seleccion.CAMPO_SECTOR)
                if i == 0:
                    options['sectores'] = [limpio(t) for t in textos]
                    self.log(f"  Sectores: {options['sectores']}")
                if i >= len(opciones):
                    self._cerrar_desplegables()
                    break
                sector_name = limpio(textos[i])
                self._click_completo(opciones[i])
                time.sleep(1)
                try:
                    self._esperar_tarifa()
                    # Sector con una sola tarifa: el POS la deja elegida y no
                    # la muestra en la lista. Va igual al template.
                    puesta = limpio(self._tarifa_mostrada() or '')
                    tarifas = []
                    if not puesta:
                        self._abrir_tarifa()
                        _, tarifas = self._leer_opciones(seleccion.XPATH_OPCION_TARIFA, timeout=3)
                    # Tarifas idénticas dentro del sector: la segunda va como
                    # "… #2" (así se la pide desde la planilla).
                    veces = {}
                    for valor in filter(None, map(limpio, [puesta] + tarifas)):
                        veces[valor] = veces.get(valor, 0) + 1
                        if veces[valor] > 1:
                            valor = f"{valor} #{veces[valor]}"
                        if valor not in options['valores']:
                            options['valores'].append(valor)
                    self._cerrar_desplegables()
                    time.sleep(0.3)
                except Exception as e:
                    self.log(f"  Error extrayendo tarifas para sector '{sector_name}': {str(e)[:120]}")
                i += 1

            self.log(f"  Valores: {options['valores']}")
            self.log(f"  Tipos documento: {options['tipos_documento']} (estándar)")
            self.log(f"✓ Opciones extraídas: {len(options['funciones'])} funciones, "
                     f"{len(options['sectores'])} sectores, {len(options['valores'])} valores")

            return options

        except PaginaInesperada as e:
            self.log(f"✗ {e}")
            self._guardar_diagnostico('template')
            return None
        except Exception as e:
            self.log(f"✗ Error extrayendo opciones del evento: {e}")
            import traceback
            self.log(f"  Detalle: {traceback.format_exc()}")
            self._guardar_diagnostico('template')
            return None

    def get_column_index(self, column_name, worksheet=None):
        """
        Get the 1-based column index for a given column name in the current worksheet.

        Args:
            column_name: Name of the column to find
            worksheet: Optional worksheet object. If not provided, uses self.current_worksheet

        Returns:
            1-based column index, or None if not found
        """
        try:
            if not self.sheet:
                return None

            # Use provided worksheet or fall back to current_worksheet attribute
            if not worksheet:
                worksheet = getattr(self, 'current_worksheet', None)

            if not worksheet:
                return None

            headers = worksheet.row_values(1)
            if column_name in headers:
                return headers.index(column_name) + 1
            return None
        except Exception as e:
            self.log(f"Error getting column index for '{column_name}': {e}")
            return None

    def login(self, email, password):
        """Realiza el login en el sistema"""
        try:
            self.log("Iniciando login...")
            self.log("Navegando a https://pos.buenalive.com/ ...")
            self.driver.get("https://pos.buenalive.com/")
            self.log("✓ Página cargada correctamente")

            # Esperar y completar email
            self.log("Esperando campo de email...")
            email_input = WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.ID, "username"))
            )
            self.log("✓ Campo de email encontrado")
            email_input.clear()
            email_input.send_keys(email)

            # Completar password
            self.log("Completando password...")
            password_input = self.driver.find_element(By.ID, "password")
            password_input.clear()
            password_input.send_keys(password)

            # Click en submit
            self.log("Haciendo click en 'Ingresar'...")
            submit_button = self.driver.find_element(By.XPATH, "//button[@type='submit' and contains(., 'Ingresar')]")
            submit_button.click()

            # Seleccionar Backoffice
            self.log("Esperando opción Backoffice...")
            backoffice_button = WebDriverWait(self.driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, "//h2[contains(text(),'Backoffice')]"))
            )
            self.log("✓ Backoffice encontrado, haciendo click...")
            backoffice_button.click()

            # Verificar que el login fue exitoso esperando elemento del dashboard
            self.log("Esperando dashboard...")
            WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.XPATH, "//li[contains(@class, 'block overflow-hidden rounded bg-white')] | //div[contains(@class, 'grid')] | //main"))
            )

            self.log("✓ Login exitoso")
            return True

        except Exception as e:
            self.log(f"✗ Error en login: {str(e)}")
            # Agregar traceback completo para debugging
            import traceback
            self.log(f"Traceback completo: {traceback.format_exc()}")

            # Intentar capturar screenshot para debugging
            try:
                screenshot_path = os.path.join(os.path.expanduser("~"), "buena-live-error.png")
                self.driver.save_screenshot(screenshot_path)
                self.log(f"Screenshot guardado en: {screenshot_path}")
            except:
                pass

            return False
    
    def get_available_events(self):
        """Obtiene la lista de eventos disponibles"""
        try:
            self.log("Obteniendo eventos disponibles...")
            
            events = []
            event_cards = self.driver.find_elements(By.XPATH, "//li[contains(@class, 'block overflow-hidden rounded bg-white')]")
            
            for card in event_cards:
                try:
                    event_name = card.find_element(By.XPATH, ".//a[contains(@class, 'font-semibold')]").text
                    emitir_button = card.find_element(By.XPATH, ".//a[contains(., 'Emitir stock')]")
                    event_href = emitir_button.get_attribute('href')
                    event_id = event_href.split('/events/')[1].split('/')[0]
                    
                    events.append({
                        'name': event_name,
                        'id': event_id,
                        'href': event_href,
                        'element': emitir_button
                    })
                    
                    self.log(f"  • {event_name} (ID: {event_id})")
                    
                except Exception as e:
                    continue
                    
            return events
            
        except Exception as e:
            self.log(f"✗ Error obteniendo eventos: {str(e)}")
            return []
            
    def connect_google_sheets(self, sheet_url):
        """Conecta con Google Sheets"""
        try:
            scope = ['https://spreadsheets.google.com/feeds',
                    'https://www.googleapis.com/auth/drive']
            
            if not os.path.exists(self.credentials_file):
                self.log("✗ No se encuentra el archivo credentials.json de Google")
                return None

            # Leer credentials.json con utf-8-sig para manejar BOM en Windows
            with open(self.credentials_file, 'r', encoding='utf-8-sig') as f:
                creds_data = json.load(f)

            creds = Credentials.from_service_account_info(creds_data, scopes=scope)
            client = gspread.authorize(creds)
            
            if '/d/' in sheet_url:
                sheet_id = sheet_url.split('/d/')[1].split('/')[0]
            else:
                sheet_id = sheet_url
                
            self.gspread_client = client
            self.sheet = client.open_by_key(sheet_id)
            self.log(f"✓ Conectado a Google Sheets")
            return self.sheet
            
        except Exception as e:
            self.log(f"✗ Error conectando Google Sheets: {str(e)}")
            return None
    
    # Spreadsheet ID used as reusable staging template (overwritten each time)
    STAGING_TEMPLATE_ID = "15R_wnhpmjmsOj5ZuG4M--wuE33sc5Y32d7cqj5if5wo"

    def create_sheet_template(self, title, event_options, share_email=None):
        """Prepare a staging Google Sheet template and return a /copy URL.

        Instead of creating a new spreadsheet (which uses the service account's
        Drive quota), this reuses an existing staging spreadsheet: clears it,
        populates it with the event's columns/validation, and returns a /copy
        URL so the user can make their own copy in their Drive.

        Args:
            title: Name for the template
            event_options: Dict from extract_event_options() with 'funciones', 'sectores', 'valores', 'tipos_documento'
            share_email: Not used (kept for API compat)

        Returns:
            /copy URL string, or None on failure
        """
        # Initialize gspread client if needed (doesn't require a sheet URL)
        if not self.gspread_client:
            try:
                scope = ['https://spreadsheets.google.com/feeds',
                        'https://www.googleapis.com/auth/drive']
                if not os.path.exists(self.credentials_file):
                    self.log("✗ No se encuentra credentials.json de Google")
                    return None
                with open(self.credentials_file, 'r', encoding='utf-8-sig') as f:
                    creds_data = json.load(f)
                creds = Credentials.from_service_account_info(creds_data, scopes=scope)
                self.gspread_client = gspread.authorize(creds)
            except Exception as e:
                self.log(f"✗ Error conectando a Google: {e}")
                return None

        try:
            self.log(f"Preparando template '{title}'...")

            # Open the existing staging template
            spreadsheet = self.gspread_client.open_by_key(self.STAGING_TEMPLATE_ID)

            # Rename the spreadsheet to match the event
            spreadsheet.update_title(title)

            # Define columns for each worksheet
            nominadas_headers = ['Nombre', 'Apellido', 'DNI', 'Tipo', 'Mail', 'Función', 'Sector', 'Cantidad', 'Valor', 'Resultado', 'Código']
            innominadas_headers = ['Cantidad', 'DNI', 'Tipo', 'Mail', 'Función', 'Sector', 'Valor', 'Resultado', 'Código']

            # Prepare worksheets: reuse sheet1 as "Nominadas", ensure "Innominadas" exists
            ws_nom = spreadsheet.sheet1
            ws_nom.update_title("Nominadas")
            ws_nom.clear()
            ws_nom.update(values=[nominadas_headers], range_name='A1')

            # Find or create "Innominadas" sheet
            ws_innom = None
            for ws in spreadsheet.worksheets():
                if ws.title == "Innominadas":
                    ws_innom = ws
                    break
            if ws_innom:
                ws_innom.clear()
            else:
                ws_innom = spreadsheet.add_worksheet(title="Innominadas", rows=500, cols=len(innominadas_headers))
            ws_innom.update(values=[innominadas_headers], range_name='A1')

            # Remove any extra worksheets beyond the two we need
            for ws in spreadsheet.worksheets():
                if ws.title not in ("Nominadas", "Innominadas"):
                    try:
                        spreadsheet.del_worksheet(ws)
                    except Exception:
                        pass

            self.log(f"  ✓ Hojas preparadas: Nominadas, Innominadas")

            # Build batch requests for data validation and formatting
            validation_requests = []

            for ws, headers in [(ws_nom, nominadas_headers), (ws_innom, innominadas_headers)]:
                ws_id = ws.id

                # Clear existing data validation on the whole sheet first
                validation_requests.append({
                    "setDataValidation": {
                        "range": {
                            "sheetId": ws_id,
                            "startRowIndex": 1,
                            "endRowIndex": 500,
                            "startColumnIndex": 0,
                            "endColumnIndex": len(headers)
                        },
                        "rule": None
                    }
                })

                for col_name, values_key in [('Tipo', 'tipos_documento'), ('Función', 'funciones'),
                                              ('Sector', 'sectores'), ('Valor', 'valores')]:
                    if col_name not in headers:
                        continue
                    values = event_options.get(values_key, [])
                    if not values:
                        continue

                    col_idx = headers.index(col_name)

                    validation_requests.append({
                        "setDataValidation": {
                            "range": {
                                "sheetId": ws_id,
                                "startRowIndex": 1,
                                "endRowIndex": 500,
                                "startColumnIndex": col_idx,
                                "endColumnIndex": col_idx + 1
                            },
                            "rule": {
                                "condition": {
                                    "type": "ONE_OF_LIST",
                                    "values": [{"userEnteredValue": v} for v in values]
                                },
                                "showCustomUi": True,
                                "strict": False
                            }
                        }
                    })

            # Formatting: bold headers, colored background, freeze first row
            for ws, headers in [(ws_nom, nominadas_headers), (ws_innom, innominadas_headers)]:
                ws_id = ws.id
                num_cols = len(headers)

                validation_requests.append({
                    "repeatCell": {
                        "range": {
                            "sheetId": ws_id,
                            "startRowIndex": 0,
                            "endRowIndex": 1,
                            "startColumnIndex": 0,
                            "endColumnIndex": num_cols
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "textFormat": {"bold": True},
                                "backgroundColor": {"red": 0.85, "green": 0.92, "blue": 1.0}
                            }
                        },
                        "fields": "userEnteredFormat(textFormat,backgroundColor)"
                    }
                })

                validation_requests.append({
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": ws_id,
                            "gridProperties": {"frozenRowCount": 1}
                        },
                        "fields": "gridProperties.frozenRowCount"
                    }
                })

                validation_requests.append({
                    "autoResizeDimensions": {
                        "dimensions": {
                            "sheetId": ws_id,
                            "dimension": "COLUMNS",
                            "startIndex": 0,
                            "endIndex": num_cols
                        }
                    }
                })

            if validation_requests:
                spreadsheet.batch_update({"requests": validation_requests})
                self.log(f"  ✓ Validación y formato aplicados")

            # Ensure the sheet is accessible by anyone with the link (needed for /copy)
            try:
                spreadsheet.share('', perm_type='anyone', role='reader')
            except Exception:
                pass  # May already be shared

            # Return /copy URL so the user creates a copy in their own Drive
            copy_url = f"https://docs.google.com/spreadsheets/d/{self.STAGING_TEMPLATE_ID}/copy"
            self.log(f"✓ Template listo. Abrí el link para copiarlo a tu Drive:")
            self.log(f"  {copy_url}")
            return copy_url

        except Exception as e:
            self.log(f"✗ Error preparando template: {e}")
            import traceback
            self.log(f"  Detalle: {traceback.format_exc()}")
            return None

    def wait_and_click(self, xpath, timeout=None, description="elemento"):
        """Helper para esperar y clickear un elemento con timeout optimizado"""
        # Timeout dinámico basado en modo headless (más rápido en headless)
        if timeout is None:
            timeout = 3 if self.headless_mode else 5

        try:
            element = WebDriverWait(self.driver, timeout).until(
                EC.element_to_be_clickable((By.XPATH, xpath))
            )
            # En modo headless, usar JavaScript para clickear
            if self.headless_mode:
                self.driver.execute_script("arguments[0].click();", element)
            else:
                self.driver.execute_script("arguments[0].scrollIntoView(true);", element)
                element.click()
            return True
        except TimeoutException:
            self.log(f"  ⚠ No se encontró {description}, intentando continuar...")
            return False
        except Exception as e:
            self.log(f"  ⚠ Error clickeando {description}: {str(e)}")
            return False
    
    def wait_and_send_keys(self, identifier, value, by=By.ID, timeout=None, description="campo"):
        """Helper para esperar y escribir en un campo con timeout optimizado"""
        # Timeout dinámico basado en modo headless
        if timeout is None:
            timeout = 3 if self.headless_mode else 5

        try:
            element = WebDriverWait(self.driver, timeout).until(
                EC.presence_of_element_located((by, identifier))
            )
            element.clear()
            element.send_keys(value)
            return True
        except TimeoutException:
            self.log(f"  ⚠ No se encontró {description}")
            return False
        except Exception as e:
            self.log(f"  ⚠ Error en {description}: {str(e)}")
            return False

    def check_duplicate_dni_error_fast(self):
        """Detecta error DNI duplicado con JavaScript rápido y recupera automáticamente"""
        try:
            # JavaScript más rápido que XPath para detectar el error
            js_check = """
            var alerts = document.querySelectorAll('div[role="alert"]');
            for (var i = 0; i < alerts.length; i++) {
                if (alerts[i].textContent.includes('duplicatedDocuments')) {
                    return true;
                }
            }
            return false;
            """

            # Verificar inmediatamente después de click
            for attempt in range(4):  # 4 intentos de 0.5s = 2 segundos total
                if self.driver.execute_script(js_check):
                    self.log(f"⚠️ DNI duplicado detectado (intento {attempt + 1}) - regresando a página de emisión")

                    # RECUPERACIÓN: Navegar directamente a página de emisión
                    if self._navigate_to_sale_page():
                        self.log("  ✓ Página de emisión lista para siguiente ticket")

                    return True
                time.sleep(0.5)

            return False
        except Exception as e:
            self.log(f"Error en verificación rápida: {str(e)}")
            return False


    # Filas seguidas con la página distinta a la esperada antes de cortar el lote
    MAX_FALLOS_DE_PAGINA = 3

    def _fallar_fila(self, motivo, pagina_inesperada=None):
        """Deja el motivo para que process_* lo escriba en 'Resultado'. Con
        `pagina_inesperada` (una etiqueta corta) además guarda el diagnóstico
        de la página: el problema no es la fila sino lo que muestra el POS."""
        self.ultimo_error = motivo
        self.log(f"  ✗ {motivo}")
        if pagina_inesperada:
            self.fallo_de_pagina = True
            self._guardar_diagnostico(pagina_inesperada)
        self.log("  ⏭️  Saltando esta entrada...")
        return False

    # Máximo de diagnósticos (captura + HTML) por sesión: si el POS cambió,
    # todas las filas fallan igual y con los primeros alcanza.
    MAX_DIAGNOSTICOS = 5

    _JS_DIAGNOSTICO = """
        const t = e => (e.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
        const q = sel => [...document.querySelectorAll(sel)];
        return {
            url: location.href,
            titulo: document.title,
            desplegables: q('button[aria-haspopup], [role=combobox], select').map(e => ({
                etiqueta: e.tagName.toLowerCase(), id: e.id, rol: e.getAttribute('role'),
                haspopup: e.getAttribute('aria-haspopup'), deshabilitado: e.disabled === true,
                texto: t(e) || e.value || ''})),
            opciones_abiertas: q('[role=option]').map(t).slice(0, 40),
            etiquetas: q('label').map(t).filter(Boolean).slice(0, 30),
            botones: q('button').map(t).filter(Boolean).slice(0, 30),
            titulos: q('h1, h2, h3').map(t).filter(Boolean).slice(0, 10),
            alertas: q('[role=alert]').map(t).filter(Boolean).slice(0, 10),
        };"""

    def _guardar_diagnostico(self, etiqueta):
        """Qué había en la página cuando no se encontró lo esperado: lo deja en
        el log y guarda captura, HTML y un resumen en ~/TicketeraBuena-diagnostico
        para poder arreglarlo sin tener que reproducirlo. Nunca corta el flujo."""
        try:
            info = self.driver.execute_script(self._JS_DIAGNOSTICO)
            self.log("  ── Diagnóstico de la página ──")
            self.log(f"  URL: {info['url']}  |  Título: {info['titulo']}")
            desplegables = [
                f"{d['id'] or '(sin id)'}='{d['texto']}'" + (" [deshabilitado]" if d['deshabilitado'] else "")
                for d in info['desplegables']]
            self.log(f"  Desplegables en la página ({len(desplegables)}): {desplegables}")
            if info['opciones_abiertas']:
                self.log(f"  Opciones abiertas: {info['opciones_abiertas']}")
            self.log(f"  Etiquetas: {info['etiquetas']}")
            self.log(f"  Botones: {info['botones']}")
            if info['titulos']:
                self.log(f"  Títulos: {info['titulos']}")
            if info['alertas']:
                self.log(f"  Alertas: {info['alertas']}")

            if self.diagnosticos_guardados >= self.MAX_DIAGNOSTICOS:
                return
            self.diagnosticos_guardados += 1
            carpeta = os.path.join(os.path.expanduser("~"), "TicketeraBuena-diagnostico")
            os.makedirs(carpeta, exist_ok=True)
            nombre = re.sub(r'[^A-Za-z0-9_-]+', '-', etiqueta)
            base = os.path.join(
                carpeta, f"{datetime.now():%Y%m%d-%H%M%S}-{self.diagnosticos_guardados}-{nombre}")
            self.driver.save_screenshot(base + ".png")
            with open(base + ".html", "w", encoding="utf-8") as f:
                f.write(self.driver.page_source)
            with open(base + ".json", "w", encoding="utf-8") as f:
                json.dump({**info, 'version': __version__, 'fila': self.current_row,
                           'motivo': self.ultimo_error}, f, ensure_ascii=False, indent=2)
            self.log(f"  Captura, HTML y resumen guardados en: {base}.png / .html / .json")
            self.log("  (mandale esos archivos a quien mantiene la ticketera)")
        except Exception as e:
            self.log(f"  ⚠ No se pudo guardar el diagnóstico: {str(e)[:120]}")

    def _leer_opciones(self, xpath, timeout):
        """Opciones abiertas de un desplegable y su texto. Usa textContent
        (no .text, que vuelve vacío mientras dura la animación de apertura) y
        espera a que ninguna esté vacía. Lista vacía si no aparece ninguna."""
        fin = time.time() + timeout
        opciones, textos = [], []
        while time.time() < fin:
            try:
                opciones = self.driver.find_elements(By.XPATH, xpath)
                textos = [(o.get_attribute('textContent') or '').strip() for o in opciones]
            except StaleElementReferenceException:
                opciones, textos = [], []
            if opciones and all(textos):
                break
            time.sleep(0.2)
        return opciones, textos

    _JS_CLICK_COMPLETO = """
        const el = arguments[0];
        for (const tipo of ['mousedown', 'mouseup', 'click']) {
            el.dispatchEvent(new MouseEvent(tipo,
                {bubbles: true, cancelable: true, view: window, button: 0}));
        }"""

    def _click_completo(self, elemento):
        """mousedown + mouseup + click. Un .click() de JavaScript solo dispara
        'click', y desde la migración del POS la opción del combobox de tarifa
        elige en 'mousedown': con .click() no quedaba nada seleccionado."""
        self.driver.execute_script(self._JS_CLICK_COMPLETO, elemento)

    def _cerrar_desplegables(self):
        """Cierra lo que haya quedado abierto (click completo fuera)."""
        try:
            self.driver.execute_script(
                "document.activeElement && document.activeElement.blur();"
                + self._JS_CLICK_COMPLETO.replace("arguments[0]", "document.body"))
        except Exception:
            pass

    def _boton_desplegable(self, campo, timeout=5):
        """Botón del desplegable `campo` (seleccion.CAMPO_*), o None si la
        página no lo tiene pasado el timeout."""
        nombre, posicion = campo
        fin = time.time() + timeout
        while True:
            try:
                botones = self.driver.find_elements(By.XPATH, seleccion.XPATH_BOTON_DESPLEGABLE)
                ids = [(b.get_attribute('id') or '') for b in botones]
                idx = seleccion.ubicar_desplegable(ids, nombre, posicion)
                if idx is not None:
                    return botones[idx]
            except StaleElementReferenceException:
                pass
            if time.time() >= fin:
                return None
            time.sleep(0.2)

    def _texto_desplegable(self, campo):
        """Lo que muestra ahora el desplegable `campo` ('' si no está)."""
        try:
            boton = self._boton_desplegable(campo, timeout=0)
            return (boton.get_attribute('textContent') or '').strip() if boton else ''
        except StaleElementReferenceException:
            return ''

    def _abrir_desplegable(self, nombre, campo, timeout=5):
        """Ubica el desplegable `campo`, espera a que esté habilitado, lo abre y
        devuelve (opciones, textos). Lanza PaginaInesperada si no está, no se
        habilita o no muestra opciones.

        El POS vuelve a dibujar el formulario cuando cambia algo (el sector se
        habilita recién al procesar la función elegida): si el botón cambia
        justo en el medio, se lo vuelve a buscar en vez de fallar la fila."""
        problema = f"No se encontró el selector de {nombre}"
        for _ in range(2):
            fin = time.time() + 3
            while True:
                try:
                    boton = self._boton_desplegable(campo, timeout=timeout)
                    if boton is None:
                        raise PaginaInesperada(f"No se encontró el selector de {nombre}")
                    if boton.is_enabled():
                        if boton.get_attribute('aria-expanded') != 'true':
                            self.driver.execute_script("arguments[0].click();", boton)
                        break
                    problema = f"El selector de {nombre} está deshabilitado"
                except StaleElementReferenceException:
                    pass
                if time.time() >= fin:
                    raise PaginaInesperada(problema)
                time.sleep(0.2)
            opciones, textos = self._leer_opciones(seleccion.XPATH_OPCION_DESPLEGABLE, timeout=3)
            if opciones:
                return opciones, textos
            problema = f"El selector de {nombre} no mostró opciones"
        raise PaginaInesperada(problema)

    def _elegir_en_desplegable(self, nombre, campo, elegir):
        """Abre el desplegable `campo`, elige la opción que indica
        `elegir(textos) -> índice` y CONFIRMA que el POS quedó mostrando esa
        opción. Devuelve el texto elegido.

        Lanza PaginaInesperada si el desplegable no está, no se habilita o no
        abre, y seleccion.SeleccionError si la fila no se resuelve a una opción
        o el POS quedó con otra."""
        opciones, textos = self._abrir_desplegable(nombre, campo)
        self.log(f"  Opciones de {nombre}: {textos}")
        idx = elegir(textos)
        self._click_completo(opciones[idx])

        esperado = seleccion.normalizar(textos[idx])
        fin = time.time() + 3
        while True:
            mostrado = self._texto_desplegable(campo)
            if seleccion.normalizar(mostrado) == esperado:
                return textos[idx]
            if time.time() >= fin:
                raise seleccion.SeleccionError(
                    f"Se pidió {nombre} '{textos[idx]}' y el POS quedó en '{mostrado}'")
            time.sleep(0.2)

    def _seleccionar_en(self, nombre, campo, elegir):
        """_elegir_en_desplegable, pero una falla deja el motivo de la fila y
        devuelve None en vez de lanzar."""
        etiqueta = re.sub(r'\s+', '-', nombre)
        try:
            return self._elegir_en_desplegable(nombre, campo, elegir)
        except seleccion.SeleccionError as e:
            self._fallar_fila(f"Error - {e}")
        except PaginaInesperada as e:
            self._fallar_fila(f"Error - {e}", pagina_inesperada=etiqueta)
        except Exception as e:
            self._fallar_fila(f"Error - No se pudo seleccionar {nombre}: {str(e)[:80]}",
                              pagina_inesperada=etiqueta)
        return None

    def _seleccionar_funcion(self, row_data):
        """PASO 1. True si quedó elegida (y confirmada) la función de la fila.
        Antes, si no encontraba el desplegable, seguía de largo sin avisar."""
        funcion = str(row_data.get('Función', '')).strip()
        self.log(f"1. Seleccionando función: {funcion or '(primera disponible)'}")
        elegida = self._seleccionar_en(
            'Función', seleccion.CAMPO_FUNCION,
            lambda textos: seleccion.elegir_funcion(funcion, textos))
        if elegida is None:
            return False
        self.log(f"  ✓ Función seleccionada: {elegida}")
        return True

    _JS_PONER_VALOR = """
        const el = arguments[0], valor = String(arguments[1]);
        Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')
            .set.call(el, valor);
        el.dispatchEvent(new Event('input', {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));"""

    def _poner_cantidad(self, cantidad):
        """PASO 4 de innominados. True si el POS quedó con esa cantidad.

        Desde la migración del POS el campo es un input controlado por React:
        asignarle el.value = N y disparar 'input' (lo que se hacía antes) deja
        el número a la vista pero React no se entera y la cantidad real sigue
        en 1. Hay que usar el setter nativo del input. Después se relee el
        campo: si el POS recortó el número (máximo de la tarifa) o no lo tomó,
        lo vuelve a dibujar con SU valor y la fila falla en vez de emitir otra
        cantidad."""
        try:
            cantidad = str(int(str(cantidad).strip()))
        except ValueError:
            return self._fallar_fila(f"Error - Cantidad inválida: '{cantidad}'")
        self.log(f"4. Ingresando cantidad desde Sheet: {cantidad}")
        try:
            campo = WebDriverWait(self.driver, 5).until(
                EC.presence_of_element_located((By.ID, "items.0.quantity")))
        except TimeoutException:
            return self._fallar_fila("Error - No se encontró el campo de cantidad",
                                     pagina_inesperada='Cantidad')
        try:
            self.driver.execute_script(self._JS_PONER_VALOR, campo, cantidad)
            time.sleep(0.5)
            mostrado = (self.driver.find_element(By.ID, "items.0.quantity")
                        .get_attribute('value') or '').strip()
        except Exception as e:
            return self._fallar_fila(f"Error - No se pudo poner la cantidad: {str(e)[:80]}",
                                     pagina_inesperada='Cantidad')
        if mostrado != cantidad:
            return self._fallar_fila(
                f"Error - Se pidió cantidad {cantidad} y el POS quedó en '{mostrado}' "
                f"(¿supera el máximo de la tarifa?)")
        self.log(f"  ✓ Cantidad ingresada: {cantidad}")
        return True

    def _abrir_tarifa(self):
        """Abre el combobox de tarifa (se habilita al elegir sector). El POS lo
        vuelve a montar cuando cambia el sector: si cambia justo al abrirlo, se
        reintenta. TimeoutException si no aparece habilitado."""
        for intento in (1, 2):
            try:
                boton = WebDriverWait(self.driver, 5).until(
                    EC.element_to_be_clickable((By.XPATH, seleccion.XPATH_BOTON_TARIFA)))
                self.driver.execute_script("arguments[0].click();", boton)
                return
            except StaleElementReferenceException:
                if intento == 2:
                    raise

    def _esperar_tarifa(self):
        """Espera a que el combobox de tarifa esté habilitado (lo está recién
        cuando hay sector). TimeoutException si no."""
        return WebDriverWait(self.driver, 5).until(
            EC.element_to_be_clickable((By.XPATH, seleccion.XPATH_BOTON_TARIFA)))

    def _aceptar_tarifa_puesta(self, valor, puesta):
        """La tarifa que el POS dejó elegida sola (la única del sector) vale
        solo si es la que pide la fila. Si la planilla pide otra, la fila
        falla: nunca se emite "con la que quedó"."""
        self.log(f"  El POS ya dejó elegida la única tarifa del sector: {puesta}")
        try:
            seleccion.elegir_tarifa(valor, [puesta])
        except seleccion.SeleccionError as e:
            return self._fallar_fila(f"Error - {e}")
        # Se vuelve a leer: tiene que seguir puesta (p. ej. después de cerrar
        # la lista que se abrió para mirarla).
        mostrado = (self._tarifa_mostrada() or '').strip()
        if seleccion.normalizar(mostrado) != seleccion.normalizar(puesta):
            return self._fallar_fila(
                f"Error - El POS tenía elegida la tarifa '{puesta}' y quedó en '{mostrado}'",
                pagina_inesperada='Tarifa')
        self.log(f"  ✓ Tarifa seleccionada: {puesta} (el POS ya la dejó elegida)")
        return True

    def _tarifa_mostrada(self):
        """Lo que muestra el combobox de tarifa: el valor del input que está
        junto a su botón (no "el primer combobox de la página", que podría ser
        otro). None si no se puede leer."""
        try:
            boton = self.driver.find_element(By.XPATH, seleccion.XPATH_BOTON_TARIFA)
            return self.driver.execute_script(
                "const i = arguments[0].parentElement.querySelector('input');"
                "return i ? i.value : null;", boton)
        except Exception:
            return None

    def _seleccionar_sector_y_tarifa(self, row_data):
        """PASO 2 y 3. Devuelve True si quedaron elegidos el sector y la tarifa
        que pide la fila. Nunca cae en 'la primera opción': si la fila no se
        resuelve a una única opción, la fila falla con el motivo."""
        sector = row_data.get('Sector', '')
        valor = row_data.get('Valor', '')

        # PASO 2: Sector
        self.log(f"2. Seleccionando sector: {sector}")
        elegido = self._seleccionar_en(
            'Sector', seleccion.CAMPO_SECTOR,
            lambda textos: seleccion.elegir_sector(sector, textos))
        if elegido is None:
            return False
        self.log(f"  ✓ Sector seleccionado: {elegido}")

        # PASO 3: Tarifa
        self.log(f"3. Seleccionando tarifa: {valor}")
        try:
            self._esperar_tarifa()
            # Sector con una sola tarifa: el POS ya la dejó elegida y la saca
            # de la lista (que queda en "No results").
            puesta = (self._tarifa_mostrada() or '').strip()
            opciones, textos = [], []
            if not puesta:
                self._abrir_tarifa()
                opciones, textos = self._leer_opciones(seleccion.XPATH_OPCION_TARIFA, timeout=3)
                if not opciones:
                    # Lista vacía: o el sector no tiene tarifas, o el POS tardó
                    # en mostrar la que dejó elegida.
                    puesta = (self._tarifa_mostrada() or '').strip()
                    self._cerrar_desplegables()
        except TimeoutException:
            return self._fallar_fila("Error - No se encontró el selector de Tarifa",
                                     pagina_inesperada='Tarifa')
        except Exception as e:
            return self._fallar_fila(f"Error - No se pudo seleccionar tarifa: {str(e)[:80]}",
                                     pagina_inesperada='Tarifa')
        if puesta:
            return self._aceptar_tarifa_puesta(valor, puesta)
        try:
            self.log(f"  Opciones de Tarifa: {textos}")
            try:
                tarifa = seleccion.resolver_tarifa(valor, textos)
            except seleccion.SeleccionError as e:
                return self._fallar_fila(f"Error - {e}")
            idx = tarifa.indice
            # Tarifas idénticas (mismo texto): solo el orden las distingue. Si
            # en este lote el POS mostraba otra cantidad de iguales, la lista
            # cambió (p. ej. se agotó una) y "la primera" ya es otra tarifa:
            # no se sigue emitiendo con otra sin que alguien lo vea.
            clave = (seleccion.normalizar(elegido), seleccion.normalizar(textos[idx]))
            antes = self.tarifas_iguales_vistas.setdefault(clave, tarifa.iguales)
            if antes != tarifa.iguales:
                return self._fallar_fila(
                    f"Error - En este lote el POS mostraba {antes} tarifas '{textos[idx]}' en "
                    f"{elegido} y ahora muestra {tarifa.iguales}: cambió la lista (¿se agotó "
                    f"una?). Revisá el POS y volvé a iniciar el proceso para seguir")
            cual = ''
            if tarifa.iguales > 1:
                cual = f" (la #{tarifa.posicion or 1} de {tarifa.iguales} iguales)"
            if tarifa.aviso:
                self.aviso_fila = tarifa.aviso
                self.log(f"  ⚠ {tarifa.aviso}")
            self._click_completo(opciones[idx])

            # Confirmar que el POS quedó con esa tarifa (y no vacío o con otra)
            esperado = seleccion.normalizar(textos[idx])
            fin = time.time() + 3
            while True:
                mostrado = self._tarifa_mostrada()
                if mostrado is None:
                    self.log("  ⚠ No se pudo leer la tarifa elegida para confirmarla; se continúa")
                    break
                if seleccion.normalizar(mostrado) == esperado:
                    break
                if time.time() >= fin:
                    return self._fallar_fila(
                        f"Error - Se pidió tarifa '{textos[idx]}' y el POS quedó en '{mostrado}'",
                        pagina_inesperada='Tarifa')
                time.sleep(0.2)
            self.log(f"  ✓ Tarifa seleccionada: {textos[idx]}{cual}")
        except Exception as e:
            return self._fallar_fila(f"Error - No se pudo seleccionar tarifa: {str(e)[:80]}",
                                     pagina_inesperada='Tarifa')
        return True

    def emitir_ticket_completo(self, row_data, row_number):
        """Proceso completo de emisión de ticket siguiendo el flujo exacto"""
        start_time = time.time()  # Inicio del timer de performance
        try:
            self.log(f"\n=== Procesando fila {row_number}: {row_data.get('Nombre')} {row_data.get('Apellido')} ===")

            # Set current row for error handling
            self.current_row = row_number

            # PASO 1: Función (reglas en seleccion.py)
            if not self._seleccionar_funcion(row_data):
                self._navigate_to_sale_page()
                return None

            # PASO 2 y 3: Sector y tarifa (reglas en seleccion.py)
            if not self._seleccionar_sector_y_tarifa(row_data):
                self._navigate_to_sale_page()
                return None

            # PASO 4: Cantidad (siempre 1, ya viene por defecto)
            self.log("4. Cantidad: 1 (default)")
            
            # PASO 5: Click en CONTINUAR antes de cargar asistentes
            self.log("5. Haciendo click en Continuar...")
            continuar_clicked = self.wait_and_click(
                "//button[@type='submit' and contains(., 'Continuar') and contains(@class, 'self-end')]",
                timeout=5,
                description="botón Continuar"
            )
            
            if not continuar_clicked:
                # Intentar con otro selector
                self.wait_and_click(
                    "//button[contains(@class, 'bg-primary-600') and contains(., 'Continuar')]",
                    timeout=3,
                    description="botón Continuar alternativo"
                )

            # PASO 6: Cargar asistentes
            self.log("6. Cargando asistentes...")
            cargar_asistentes = self.wait_and_click(
                "//button[contains(., 'Cargar asistentes')]",
                description="botón cargar asistentes"
            )
            
            if cargar_asistentes:
                # Llenar datos del asistente
                nombre = str(row_data.get('Nombre', ''))
                apellido = str(row_data.get('Apellido', ''))

                # Limpiar DNI: solo letras y números (soporta pasaportes alfanuméricos)
                # Convertir a string primero (Google Sheets puede devolver números como int)
                dni_raw = str(row_data.get('DNI', ''))
                dni = re.sub(r'[^a-zA-Z0-9]', '', dni_raw)
                if dni != dni_raw:
                    self.log(f"  DNI limpiado: '{dni_raw}' → '{dni}'")

                # Leer tipo de documento del Sheet (DNI, CI, Pasaporte, Otro)
                tipo_documento = str(row_data.get('Tipo', 'DNI')).strip()

                # PASO 6b: Seleccionar tipo de documento
                self.log(f"6b. Seleccionando tipo de documento del Sheet: {tipo_documento}")

                # Sin tipo de documento válido la fila NO se emite (evita emitir
                # documentación con un tipo que no es el de la persona).
                elegido = self._seleccionar_en(
                    'tipo de documento', seleccion.CAMPO_TIPO_DOCUMENTO,
                    lambda textos: seleccion.elegir_exacta(tipo_documento, textos, 'Tipo de documento'))
                if elegido is None:
                    self._navigate_to_sale_page()
                    return None
                self.log(f"  ✓ Tipo de documento seleccionado: {elegido}")

                self.wait_and_send_keys("holders.0.firstName", nombre, description="nombre")
                self.wait_and_send_keys("holders.0.lastName", apellido, description="apellido")
                self.wait_and_send_keys("holders.0.documentNumber", dni, description="DNI")
                
                # PASO 7: Guardar asistentes
                self.log("7. Guardando asistentes...")
                self.wait_and_click(
                    "//button[@type='submit' and contains(., 'Guardar asistentes')]",
                    description="guardar asistentes"
                )


            # PASO 8: Omitir (si aparece)
            self.log("8. Buscando botón Omitir...")
            self.wait_and_click(
                "//button[contains(., 'Omitir')]",
                timeout=3,
                description="omitir"
            )

            # PASO 9: Seleccionar Quentro
            self.log("9. Seleccionando Quentro...")
            self.wait_and_click(
                "//button[contains(@class, 'group') and contains(., 'Quentro')]",
                description="Quentro"
            )

            # PASO 10: Seleccionar enviar por email
            self.log("10. Seleccionando enviar por email...")
            self.wait_and_click(
                "//button[contains(@class, 'group') and contains(., 'Enviar por email')]",
                description="enviar por email"
            )
            # PASO 11: Ingresar email y continuar
            email = str(row_data.get('Mail', ''))
            if email:
                self.log(f"11. Ingresando email: {email}")
                self.wait_and_send_keys("email", email, description="email")

                # Click en Continuar después del email
                self.log("11b. Haciendo click en Continuar después del email...")
                continuar_email = self.wait_and_click(
                    "//button[@type='submit' and contains(., 'Continuar') and contains(@class, 'self-end')]",
                    timeout=5,
                    description="botón Continuar después de email"
                )
                
                if not continuar_email:
                    # Intentar selector alternativo
                    self.wait_and_click(
                        "//button[@type='submit' and contains(@class, 'bg-primary-600') and contains(., 'Continuar')]",
                        timeout=3,
                        description="botón Continuar alternativo"
                    )

                # Esperar a que cargue la siguiente sección
                time.sleep(1)

                # PASO 12: Omitir (si aparece nuevamente)
                self.log("12. Buscando segundo botón Omitir...")
                self.wait_and_click(
                    "//div[contains(@class, 'border-t')]//button[@type='button' and contains(., 'Omitir')]",
                    timeout=5,
                    description="omitir pequeño"
                )
            
            # PASO 13: Reservar entradas
            self.log("13. Reservando entradas...")
            reservar = self.wait_and_click(
                "//button[contains(., 'Reservar entradas')]",
                description="reservar entradas"
            )
            
            if not reservar:
                self.wait_and_click(
                    "//button[contains(@class, 'bg-primary-600') and contains(@class, 'text-base')]",
                    description="botón principal"
                )

            # VERIFICAR ERROR DNI DUPLICADO INMEDIATAMENTE (antes de esperar carga)
            if self.check_duplicate_dni_error_fast():
                self.log("⚠️ DNI DUPLICADO detectado - marcando error y continuando con siguiente ticket")
                return "ERROR_DNI_DUPLICADO"

            # Solo si no hay error, esperar que aparezcan las opciones de pago
            try:
                WebDriverWait(self.driver, 10).until(
                    EC.presence_of_element_located((By.XPATH,
                        "//div[@role='radiogroup'] | //button[@type='submit' and contains(., 'Pagar')]"))
                )
                self.log("✓ Opciones de pago cargadas correctamente")
                time.sleep(0.5)  # Micro-delay para estabilización
            except TimeoutException:
                self.log("⚠ Opciones de pago tardaron en cargar")

            # PASO 14: Seleccionar Cortesía como forma de pago si está disponible
            # (aplica para cualquier tarifa de $0, no solo las que se llaman "Cortesía")
            try:
                cortesia_radio = self.driver.find_elements(By.XPATH,
                    "//div[@role='radiogroup']//p[text()='Cortesía']/ancestor::div[@role='radio']")
                if cortesia_radio:
                    self.log("14. Seleccionando Cortesía como forma de pago...")
                    cortesia_seleccionada = self.wait_and_click(
                        "//div[@role='radiogroup']//p[text()='Cortesía']/ancestor::div[@role='radio']",
                        timeout=5,
                        description="botón radio Cortesía"
                    )
                    if cortesia_seleccionada:
                        self.log("  ✓ Cortesía seleccionada exitosamente")
                    else:
                        self.log("  ⚠ No se pudo seleccionar Cortesía, continuando...")
                else:
                    self.log("14. No se encontró opción Cortesía (pago normal)")
            except Exception:
                self.log("14. No se encontró opción Cortesía (pago normal)")

            # PASO 15: Pagar
            self.log("15. Confirmando pago...")
            pagar = self.wait_and_click(
                "//button[@type='submit' and contains(., 'Pagar')]",
                description="pagar"
            )
            
            if not pagar:
                self.wait_and_click(
                    "//button[contains(@class, 'bg-primary-600') and (contains(., 'Confirmar') or contains(., 'Finalizar'))]",
                    description="confirmar/finalizar"
                )
            
            # PASO 16: Esperar confirmación y capturar número de ticket
            # Esperar que aparezca el número de ticket (en lugar de sleep de 5 segundos)
            try:
                WebDriverWait(self.driver, 10).until(
                    EC.presence_of_element_located((By.XPATH,
                        "//p[contains(@class, 'text-gray-500') and contains(text(), '#')] | "
                        "//span[contains(text(), '#')] | "
                        "//div[contains(text(), '#')] | "
                        "//*[contains(@class, 'text-sm') and contains(text(), '#')]"))
                )
            except TimeoutException:
                self.log("  ⚠ No se detectó número de ticket rápidamente")

            # PASO 16: Capturar número de ticket
            self.log("16. Capturando número de ticket...")
            ticket_number = self.capture_ticket_number()
            
            if ticket_number:
                duration = time.time() - start_time
                self.log(f"✓ Ticket generado: {ticket_number}")
                self.log(f"⏱️ TICKET {ticket_number} EMITIDO EN {duration:.1f} SEGUNDOS")

                # PASO 17: Realizar otra venta
                self.log("17. Preparando siguiente venta...")
                self.wait_and_click(
                    "//button[contains(., 'Realizar otra venta')]",
                    timeout=5,
                    description="realizar otra venta"
                )

                return ticket_number
            else:
                self.log("✗ No se pudo capturar el número de ticket")
                self._navigate_to_sale_page()
                return None

        except Exception as e:
            self.log(f"✗ Error en emisión: {str(e)}")
            self._navigate_to_sale_page()
            return None

    def emitir_ticket_innominado(self, row_data, row_number):
        """Proceso completo de emisión de ticket innominado (sin datos personales)"""
        start_time = time.time()  # Inicio del timer de performance
        try:
            self.log(f"\n=== Procesando INNOMINADO fila {row_number} ===")

            # Set current row for error handling
            self.current_row = row_number

            # PASO 1: Función (reglas en seleccion.py)
            if not self._seleccionar_funcion(row_data):
                self._navigate_to_sale_page()
                return None

            # PASO 2 y 3: Sector y tarifa (reglas en seleccion.py)
            if not self._seleccionar_sector_y_tarifa(row_data):
                self._navigate_to_sale_page()
                return None

            # PASO 4: Cantidad (DIFERENTE: la de la planilla). Si el POS no queda
            # con esa cantidad la fila NO se emite: antes seguía "con el valor
            # por defecto", o sea emitía 1 entrada aunque la planilla pidiera más.
            if not self._poner_cantidad(row_data.get('Cantidad', '1')):
                self._navigate_to_sale_page()
                return None

            # PASO 5: Click en CONTINUAR (IDÉNTICO A NOMINADOS)
            self.log("5. Haciendo click en Continuar...")
            continuar_clicked = self.wait_and_click(
                "//button[@type='submit' and contains(., 'Continuar') and contains(@class, 'self-end')]",
                timeout=5,
                description="botón Continuar"
            )

            if not continuar_clicked:
                # Intentar con otro selector
                self.wait_and_click(
                    "//button[contains(@class, 'bg-primary-600') and contains(., 'Continuar')]",
                    timeout=3,
                    description="botón Continuar alternativo"
                )

            # PASO 6: OMITIR DIRECTAMENTE (COMPLETAMENTE DIFERENTE)
            self.log("6. Omitiendo carga de asistentes...")
            omitir_clicked = self.wait_and_click(
                "//button[@type='submit' and contains(., 'Omitir')]",
                timeout=5,
                description="botón Omitir"
            )

            if not omitir_clicked:
                # Intentar selector alternativo
                self.wait_and_click(
                    "//button[contains(@class, 'bg-primary-600') and contains(., 'Omitir')]",
                    timeout=3,
                    description="botón Omitir alternativo"
                )

            # PASO 7-16: IDÉNTICO A NOMINADOS (empezando desde paso 8 de nominados)

            # PASO 7: Omitir (si aparece)
            self.log("7. Buscando botón Omitir...")
            self.wait_and_click(
                "//button[contains(., 'Omitir')]",
                timeout=3,
                description="omitir"
            )

            # PASO 8: Seleccionar Quentro
            self.log("8. Seleccionando Quentro...")
            self.wait_and_click(
                "//button[contains(@class, 'group') and contains(., 'Quentro')]",
                description="Quentro"
            )

            # PASO 9: Seleccionar enviar por email
            self.log("9. Seleccionando enviar por email...")
            self.wait_and_click(
                "//button[contains(@class, 'group') and contains(., 'Enviar por email')]",
                description="enviar por email"
            )

            # PASO 10: Ingresar email y continuar
            email = str(row_data.get('Mail', ''))
            if email:
                self.log(f"10. Ingresando email: {email}")
                self.wait_and_send_keys("email", email, description="email")

                # Click en Continuar después del email
                self.log("10b. Haciendo click en Continuar después del email...")
                continuar_email = self.wait_and_click(
                    "//button[@type='submit' and contains(., 'Continuar') and contains(@class, 'self-end')]",
                    timeout=5,
                    description="botón Continuar después de email"
                )

                if not continuar_email:
                    # Intentar selector alternativo
                    self.wait_and_click(
                        "//button[@type='submit' and contains(@class, 'bg-primary-600') and contains(., 'Continuar')]",
                        timeout=3,
                        description="botón Continuar alternativo"
                    )

                # Esperar a que cargue la siguiente sección
                time.sleep(1)

                # PASO 11: Omitir (si aparece nuevamente)
                self.log("11. Buscando segundo botón Omitir...")
                self.wait_and_click(
                    "//div[contains(@class, 'border-t')]//button[@type='button' and contains(., 'Omitir')]",
                    timeout=5,
                    description="omitir pequeño"
                )

            # PASO 12: Reservar entradas
            self.log("12. Reservando entradas...")
            reservar = self.wait_and_click(
                "//button[contains(., 'Reservar entradas')]",
                description="reservar entradas"
            )

            if not reservar:
                self.wait_and_click(
                    "//button[contains(@class, 'bg-primary-600') and contains(@class, 'text-base')]",
                    description="botón principal"
                )

            # VERIFICAR ERROR DNI DUPLICADO INMEDIATAMENTE (antes de esperar carga)
            if self.check_duplicate_dni_error_fast():
                self.log("⚠️ DNI DUPLICADO detectado - marcando error y continuando con siguiente ticket")
                return "ERROR_DNI_DUPLICADO"

            # Solo si no hay error, esperar que aparezcan las opciones de pago
            try:
                WebDriverWait(self.driver, 10).until(
                    EC.presence_of_element_located((By.XPATH,
                        "//div[@role='radiogroup'] | //button[@type='submit' and contains(., 'Pagar')]"))
                )
                self.log("✓ Opciones de pago cargadas correctamente")
                time.sleep(0.5)  # Micro-delay para estabilización
            except TimeoutException:
                self.log("⚠ Opciones de pago tardaron en cargar")

            # PASO 13: Seleccionar Cortesía como forma de pago si está disponible
            # (aplica para cualquier tarifa de $0, no solo las que se llaman "Cortesía")
            try:
                cortesia_radio = self.driver.find_elements(By.XPATH,
                    "//div[@role='radiogroup']//p[text()='Cortesía']/ancestor::div[@role='radio']")
                if cortesia_radio:
                    self.log("13. Seleccionando Cortesía como forma de pago...")
                    cortesia_seleccionada = self.wait_and_click(
                        "//div[@role='radiogroup']//p[text()='Cortesía']/ancestor::div[@role='radio']",
                        timeout=5,
                        description="botón radio Cortesía"
                    )
                    if cortesia_seleccionada:
                        self.log("  ✓ Cortesía seleccionada exitosamente")
                    else:
                        self.log("  ⚠ No se pudo seleccionar Cortesía, continuando...")
                else:
                    self.log("13. No se encontró opción Cortesía (pago normal)")
            except Exception:
                self.log("13. No se encontró opción Cortesía (pago normal)")

            # PASO 14: Pagar
            self.log("14. Confirmando pago...")
            pagar = self.wait_and_click(
                "//button[@type='submit' and contains(., 'Pagar')]",
                description="pagar"
            )

            if not pagar:
                self.wait_and_click(
                    "//button[contains(@class, 'bg-primary-600') and (contains(., 'Confirmar') or contains(., 'Finalizar'))]",
                    description="confirmar/finalizar"
                )

            # PASO 15: Esperar confirmación y capturar número de ticket
            try:
                WebDriverWait(self.driver, 10).until(
                    EC.presence_of_element_located((By.XPATH,
                        "//p[contains(@class, 'text-gray-500') and contains(text(), '#')] | "
                        "//span[contains(text(), '#')] | "
                        "//div[contains(text(), '#')] | "
                        "//*[contains(@class, 'text-sm') and contains(text(), '#')]"))
                )
            except TimeoutException:
                self.log("  ⚠ No se detectó número de ticket rápidamente")

            # PASO 16: Capturar número de ticket
            self.log("15. Capturando número de ticket...")
            ticket_number = self.capture_ticket_number()

            if ticket_number:
                duration = time.time() - start_time
                self.log(f"✓ Ticket innominado generado: {ticket_number}")
                self.log(f"⏱️ TICKET INNOMINADO {ticket_number} EMITIDO EN {duration:.1f} SEGUNDOS")

                # PASO 17: Realizar otra venta
                self.log("16. Preparando siguiente venta...")
                self.wait_and_click(
                    "//button[contains(., 'Realizar otra venta')]",
                    timeout=5,
                    description="realizar otra venta"
                )

                return ticket_number
            else:
                self.log("✗ No se pudo capturar el número de ticket innominado")
                return None

        except Exception as e:
            self.log(f"✗ Error en emisión innominada: {str(e)}")
            self._navigate_to_sale_page()
            return None

    def capture_ticket_number(self):
        """Captura el número de ticket de la confirmación"""
        try:
            patterns = [
                "//p[contains(@class, 'text-gray-500') and contains(text(), '#')]",
                "//span[contains(text(), '#')]",
                "//div[contains(text(), '#')]",
                "//*[contains(@class, 'text-sm') and contains(text(), '#')]"
            ]
            
            for pattern in patterns:
                try:
                    elements = self.driver.find_elements(By.XPATH, pattern)
                    for elem in elements:
                        text = elem.text.strip()
                        if '#' in text and any(c.isdigit() for c in text):
                            match = re.search(r'#\d+', text)
                            if match:
                                return match.group()
                except:
                    continue
            
            return None
            
        except Exception as e:
            self.log(f"Error capturando ticket: {str(e)}")
            return None
    
    def _resultado_ok(self):
        """Lo que va a 'Resultado' en una fila emitida: 'Procesado', más el
        aviso si para emitirla hubo que elegir entre tarifas idénticas."""
        return f"Procesado - {self.aviso_fila}" if self.aviso_fila else 'Procesado'

    def process_nominadas(self, worksheet_name="Nominadas"):
        """Procesa todos los tickets nominados"""
        try:
            worksheet = self.sheet.worksheet(worksheet_name)
            self.current_worksheet = worksheet  # Set current worksheet for get_column_index()
            records = worksheet.get_all_records()

            self.log(f"\n{'='*50}")
            self.log(f"Iniciando procesamiento de {len(records)} registros")
            self.log(f"{'='*50}\n")

            # Obtener índices de columnas
            headers = worksheet.row_values(1)
            resultado_col = headers.index('Resultado') + 1 if 'Resultado' in headers else len(headers)
            codigo_col = headers.index('Código') + 1 if 'Código' in headers else len(headers) + 1
            
            processed = 0
            errors = 0
            skipped = 0
            fallos_de_pagina = 0
            self.tarifas_iguales_vistas = {}  # lote nuevo: se vuelve a mirar el POS
            
            for idx, row in enumerate(records, start=2):
                try:
                    # Verificar si ya fue procesado
                    if row.get('Código') and str(row.get('Código')).startswith('#'):
                        self.log(f"Fila {idx}: Ya procesado ({row.get('Código')}), saltando...")
                        skipped += 1
                        continue
                    
                    # Verificar datos mínimos
                    if not row.get('DNI'):
                        self.log(f"Fila {idx}: Sin DNI, saltando...")
                        worksheet.update_cell(idx, resultado_col, 'Error - Sin DNI')
                        errors += 1
                        continue
                    
                    # Emitir ticket
                    self.ultimo_error = None
                    self.fallo_de_pagina = False
                    self.aviso_fila = None
                    ticket_number = self.emitir_ticket_completo(row, idx)

                    if ticket_number == "ERROR_DNI_DUPLICADO":
                        # Marcar error específico de DNI duplicado
                        worksheet.update_cell(idx, resultado_col, 'Error - DNI duplicado')
                        errors += 1
                        self.log(f"⚠️ DNI duplicado registrado - continuando con siguiente ticket")
                    elif ticket_number:
                        # Actualizar el sheet con éxito
                        # Estado en Resultado (con el aviso de la fila, si hubo)
                        worksheet.update_cell(idx, resultado_col, self._resultado_ok())
                        worksheet.update_cell(idx, codigo_col, ticket_number)   # Número en Código
                        processed += 1
                        self.log(f"✓ Ticket emitido y actualizado en Sheet: {ticket_number}")
                    else:
                        # Marcar error genérico de procesamiento
                        worksheet.update_cell(idx, resultado_col, self.ultimo_error or 'Error - No se procesó')
                        errors += 1
                        self.log(f"⚠️ Error genérico: ticket_number = {ticket_number}")
                    
                    # Si la página no es la esperada, a todas las filas les va a
                    # pasar lo mismo: cortar en vez de marcar error en toda la planilla.
                    fallos_de_pagina = fallos_de_pagina + 1 if self.fallo_de_pagina else 0
                    if fallos_de_pagina >= self.MAX_FALLOS_DE_PAGINA:
                        self.log(f"\n⛔ Se corta el lote: {fallos_de_pagina} filas seguidas fallaron porque "
                                 f"el POS no muestra el formulario esperado ({self.ultimo_error}).")
                        self.log("   No es un problema de la planilla. Revisá el diagnóstico de arriba.")
                        break

                    # Pequeña pausa entre emisiones (menos en modo headless)
                    time.sleep(0.5 if self.headless_mode else 1)
                    
                except Exception as e:
                    self.log(f"✗ Error en fila {idx}: {str(e)}")
                    try:
                        worksheet.update_cell(idx, resultado_col, f'Error: {str(e)[:30]}')
                    except:
                        pass
                    errors += 1
            
            # Resumen final
            self.log(f"\n{'='*50}")
            self.log(f"RESUMEN DE PROCESAMIENTO:")
            self.log(f"  • Procesados exitosamente: {processed}")
            self.log(f"  • Errores: {errors}")
            self.log(f"  • Saltados (ya procesados): {skipped}")
            self.log(f"  • Total: {len(records)}")
            self.log(f"{'='*50}\n")
            
        except Exception as e:
            self.log(f"✗ Error general: {str(e)}")

    def process_innominadas(self, worksheet_name="Innominadas"):
        """Procesa todos los tickets innominados"""
        try:
            # Intentar "Innominadas" primero, luego "innominadas"
            try:
                worksheet = self.sheet.worksheet(worksheet_name)
            except:
                worksheet = self.sheet.worksheet(worksheet_name.lower())

            self.current_worksheet = worksheet  # Set current worksheet for get_column_index()
            records = worksheet.get_all_records()

            self.log(f"\n{'='*50}")
            self.log(f"Iniciando procesamiento de {len(records)} tickets INNOMINADOS")
            self.log(f"{'='*50}\n")

            # Obtener índices de columnas
            headers = worksheet.row_values(1)
            resultado_col = headers.index('Resultado') + 1 if 'Resultado' in headers else len(headers)
            codigo_col = headers.index('Código') + 1 if 'Código' in headers else len(headers) + 1

            processed = 0
            errors = 0
            skipped = 0
            fallos_de_pagina = 0
            self.tarifas_iguales_vistas = {}  # lote nuevo: se vuelve a mirar el POS

            for idx, row in enumerate(records, start=2):
                try:
                    # Verificar si ya fue procesado
                    if row.get('Código') and str(row.get('Código')).startswith('#'):
                        self.log(f"Fila {idx}: Ya procesado ({row.get('Código')}), saltando...")
                        skipped += 1
                        continue

                    # VALIDACIÓN DIFERENTE: Verificar Cantidad
                    cantidad = str(row.get('Cantidad', '0'))
                    try:
                        cantidad_int = int(cantidad)
                    except:
                        cantidad_int = 0

                    if cantidad_int <= 0:
                        self.log(f"Fila {idx}: Cantidad inválida o 0, saltando...")
                        worksheet.update_cell(idx, resultado_col, 'Error - Cantidad inválida')
                        errors += 1
                        continue

                    # LLAMAR FUNCIÓN INNOMINADA
                    self.ultimo_error = None
                    self.fallo_de_pagina = False
                    self.aviso_fila = None
                    ticket_number = self.emitir_ticket_innominado(row, idx)

                    if ticket_number == "ERROR_DNI_DUPLICADO":
                        # Marcar error específico de DNI duplicado
                        worksheet.update_cell(idx, resultado_col, 'Error - DNI duplicado')
                        errors += 1
                        self.log(f"⚠️ DNI duplicado registrado - continuando con siguiente ticket")
                    elif ticket_number:
                        # Actualizar el sheet con éxito
                        # Estado en Resultado (con el aviso de la fila, si hubo)
                        worksheet.update_cell(idx, resultado_col, self._resultado_ok())
                        worksheet.update_cell(idx, codigo_col, ticket_number)   # Número en Código
                        processed += 1
                        self.log(f"✓ Ticket innominado emitido y actualizado en Sheet: {ticket_number}")
                    else:
                        # Marcar error genérico de procesamiento
                        worksheet.update_cell(idx, resultado_col, self.ultimo_error or 'Error - No se procesó')
                        errors += 1
                        self.log(f"⚠️ Error genérico: ticket_number = {ticket_number}")

                    # Si la página no es la esperada, a todas las filas les va a
                    # pasar lo mismo: cortar en vez de marcar error en toda la planilla.
                    fallos_de_pagina = fallos_de_pagina + 1 if self.fallo_de_pagina else 0
                    if fallos_de_pagina >= self.MAX_FALLOS_DE_PAGINA:
                        self.log(f"\n⛔ Se corta el lote: {fallos_de_pagina} filas seguidas fallaron porque "
                                 f"el POS no muestra el formulario esperado ({self.ultimo_error}).")
                        self.log("   No es un problema de la planilla. Revisá el diagnóstico de arriba.")
                        break

                    # Pequeña pausa entre emisiones (menos en modo headless)
                    time.sleep(0.5 if self.headless_mode else 1)

                except Exception as e:
                    self.log(f"✗ Error en fila {idx}: {str(e)}")
                    try:
                        worksheet.update_cell(idx, resultado_col, f'Error: {str(e)[:30]}')
                    except:
                        pass
                    errors += 1

            # Resumen final
            self.log(f"\n{'='*50}")
            self.log(f"RESUMEN DE PROCESAMIENTO INNOMINADOS:")
            self.log(f"  • Procesados exitosamente: {processed}")
            self.log(f"  • Errores: {errors}")
            self.log(f"  • Saltados (ya procesados): {skipped}")
            self.log(f"  • Total: {len(records)}")
            self.log(f"{'='*50}\n")

        except Exception as e:
            self.log(f"✗ Error general innominados: {str(e)}")

    def log(self, message):
        """Loguea mensajes en la interfaz y consola"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        log_message = f"[{timestamp}] {message}"
        print(log_message)
        if self.log_text:
            self.log_text.insert(tk.END, log_message + "\n")
            self.log_text.see(tk.END)
            self.log_text.update()

# Interfaz gráfica con opción de headless
class AutomationGUI:
    def __init__(self):
        # Windows DPI awareness: must be set BEFORE creating Tk root
        if sys.platform == 'win32':
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except (AttributeError, OSError):
                pass
        self.root = tk.Tk()
        self.root.title(f"Ticketera Buena v{__version__}")
        self.root.geometry("700x800")
        self.automation = None
        self.available_events = []
        self.conectado = False
        self.ocupado = False  # Conectando, emitiendo o creando template
        self.credential_manager = CredentialManager()
        self.updater_instance = None
        self.setup_ui()

        # Check for updates on startup (after 3 seconds, non-blocking)
        self.root.after(3000, self.check_for_updates_silently)
        
    def setup_ui(self):
        # Frame de credenciales
        cred_frame = ttk.LabelFrame(self.root, text="Credenciales", padding="10")
        cred_frame.pack(fill="x", padx=10, pady=5)
        
        ttk.Label(cred_frame, text="Email:").grid(row=0, column=0, sticky="w", pady=5)
        self.email_entry = ttk.Entry(cred_frame, width=40)
        self.email_entry.grid(row=0, column=1, pady=5)

        ttk.Label(cred_frame, text="Contraseña:").grid(row=1, column=0, sticky="w", pady=5)
        self.password_entry = ttk.Entry(cred_frame, width=40, show="*")
        self.password_entry.grid(row=1, column=1, pady=5)

        # Checkbox para guardar credenciales
        self.save_credentials_var = tk.BooleanVar()
        self.save_credentials_checkbox = ttk.Checkbutton(
            cred_frame,
            text="Guardar credenciales",
            variable=self.save_credentials_var,
            command=self.on_save_credentials_toggle
        )
        self.save_credentials_checkbox.grid(row=2, column=1, sticky="w", pady=5)

        # Auto-cargar credenciales si existen
        self.load_saved_credentials()

        # Frame de actualizaciones
        update_frame = ttk.LabelFrame(self.root, text="Actualizaciones", padding="10")
        update_frame.pack(fill="x", padx=10, pady=5)

        # Version info and update button
        update_info_frame = tk.Frame(update_frame)
        update_info_frame.pack(fill="x")

        ttk.Label(update_info_frame, text=f"Versión actual: {__version__}").pack(side="left", padx=5)

        self.check_updates_button = ttk.Button(
            update_info_frame,
            text="Buscar actualizaciones",
            command=self.check_for_updates_ui
        )
        self.check_updates_button.pack(side="left", padx=5)

        # Update status label
        self.update_status_label = ttk.Label(update_frame, text="")
        self.update_status_label.pack(fill="x", pady=5)

        # Progress bar (hidden by default)
        self.update_progress = ttk.Progressbar(
            update_frame,
            mode='indeterminate',
            length=300
        )

        # Frame de Google Sheets
        sheet_frame = ttk.LabelFrame(self.root, text="Google Sheets", padding="10")
        sheet_frame.pack(fill="x", padx=10, pady=5)
        
        ttk.Label(sheet_frame, text="URL del Sheet:").grid(row=0, column=0, sticky="w", pady=5)
        self.sheet_entry = ttk.Entry(sheet_frame, width=50)
        self.sheet_entry.grid(row=0, column=1, pady=5)
        
        # Frame de selección de evento
        self.event_frame = ttk.LabelFrame(self.root, text="Selección de Evento", padding="10")
        self.event_frame.pack(fill="x", padx=10, pady=5)
        
        self.event_listbox = tk.Listbox(self.event_frame, height=10)
        self.event_listbox.pack(fill="x", pady=5)
        
        self.get_events_button = ttk.Button(self.event_frame, text="Refrescar Eventos",
                                           command=self.get_events, state="disabled")
        self.get_events_button.pack(pady=5)
        

        # Botones de acción
        button_frame = tk.Frame(self.root)
        button_frame.pack(pady=10)
        
        self.connect_button = ttk.Button(button_frame, text="1. Conectar Sistemas", 
                                        command=self.connect_systems)
        self.connect_button.pack(side="left", padx=5)
        
        self.start_button = ttk.Button(button_frame, text="Iniciar Emisión Nominados",
                                      command=self.start_processing, state="disabled")
        self.start_button.pack(side="left", padx=5)

        self.start_innominados_button = ttk.Button(button_frame, text="Iniciar Emisión Innominados",
                                                   command=self.start_processing_innominados, state="disabled")
        self.start_innominados_button.pack(side="left", padx=5)

        self.create_template_button = ttk.Button(button_frame, text="Crear Template Sheet",
                                                  command=self.create_template_dialog, state="disabled")
        self.create_template_button.pack(side="left", padx=5)

        # Log area
        log_frame = ttk.LabelFrame(self.root, text="Log de Procesamiento", padding="10")
        log_frame.pack(fill="both", expand=True, padx=10, pady=5)
        
        self.log_text = scrolledtext.ScrolledText(log_frame, height=15)
        self.log_text.pack(fill="both", expand=True)
        
        # Crear automation con el modo inicial
        self.automation = TicketAutomation(headless_mode=False)
        self.automation.log_text = self.log_text
        
        # Instrucciones
        self.automation.log("=== INSTRUCCIONES ===")
        self.automation.log("1. Ingresá tus credenciales de BuenaLive")
        self.automation.log("2. Pegá la URL del Google Sheet")
        self.automation.log("3. Hacé click en 'Conectar Sistemas'")
        self.automation.log("4. Los eventos se cargarán automáticamente")
        self.automation.log("5. Seleccioná el evento y hacé click en 'Iniciar Procesamiento'")
        self.automation.log("=====================\n")

    def load_saved_credentials(self):
        """Carga automáticamente las credenciales guardadas al startup"""
        email, password = self.credential_manager.load_credentials()
        if email and password:
            self.email_entry.insert(0, email)
            self.password_entry.insert(0, password)
            self.save_credentials_var.set(True)
            if self.automation:
                self.automation.log("✓ Credenciales guardadas cargadas automáticamente")

    def on_save_credentials_toggle(self):
        """Maneja el toggle del checkbox de guardar credenciales"""
        if not self.save_credentials_var.get():
            # Si el usuario desmarca, eliminar credenciales guardadas
            self.credential_manager.clear_credentials()
            if self.automation:
                self.automation.log("✓ Credenciales eliminadas")
    
    def connect_systems(self):
        """Conecta con el sistema y Google Sheets"""
        email = self.email_entry.get()
        password = self.password_entry.get()
        sheet_url = self.sheet_entry.get()
        
        if not email or not password:
            messagebox.showerror("Error", "Completá email y contraseña")
            return
        
        if not sheet_url:
            messagebox.showerror("Error", "Ingresá la URL del Google Sheet")
            return
        
        # Un solo Chrome y una sola operación a la vez. Antes el botón volvía a
        # habilitarse al terminar de conectar y un segundo click repetía todo el
        # arranque (cerraba el Chrome recién logueado y abría otro).
        if self.ocupado:
            return
        if self.conectado and not messagebox.askyesno(
                "Ya está conectado",
                "La ticketera ya está conectada al POS y a la planilla.\n\n"
                "¿Cerrar esa sesión y conectar de nuevo?"):
            return
        self._set_ocupado(True)
        self.conectado = False

        # Cerrar driver anterior si existe
        if self.automation and self.automation.driver:
            try:
                self.automation.driver.quit()
            except Exception:
                pass

        # Crear nueva instancia con headless mode siempre activado para máximo rendimiento
        self.automation = TicketAutomation(headless_mode=True)
        self.automation.log_text = self.log_text

        thread = threading.Thread(target=self._connect_thread,
                                 args=(self.automation, email, password, sheet_url))
        thread.daemon = True
        thread.start()

    def _set_ocupado(self, ocupado):
        """Habilita o bloquea TODOS los botones que usan el Chrome. Conectar,
        emitir nominados, emitir innominados y crear template comparten un
        único navegador: dos a la vez se pisan (y reconectar en medio de una
        emisión la corta por la mitad)."""
        self.ocupado = ocupado
        listo = self.conectado and not ocupado
        self.connect_button.config(state="disabled" if ocupado else "normal")
        self.get_events_button.config(state="normal" if listo else "disabled")
        con_eventos = "normal" if (listo and self.available_events) else "disabled"
        for boton in (self.start_button, self.start_innominados_button, self.create_template_button):
            boton.config(state=con_eventos)

    def _connect_thread(self, automation, email, password, sheet_url):
        """Thread de conexión. Usa la instancia que recibe, no self.automation,
        para que nunca maneje el Chrome de otra conexión."""
        conectado = False
        try:
            if not automation.setup_driver():
                self.root.after(0, lambda: messagebox.showerror("Error", "No se pudo configurar el driver"))
                return

            if not automation.login(email, password):
                self.root.after(0, lambda: messagebox.showerror("Error", "No se pudo hacer login"))
                return

            # Guardar credenciales automáticamente después de login exitoso
            if self.save_credentials_var.get():
                if self.credential_manager.update_credentials_if_changed(email, password):
                    automation.log("✓ Credenciales guardadas automáticamente")

            if not automation.connect_google_sheets(sheet_url):
                self.root.after(0, lambda: messagebox.showerror("Error", "No se pudo conectar a Google Sheets"))
                return

            automation.log("✓ Sistemas conectados exitosamente")
            automation.log("Obteniendo eventos automáticamente...")
            conectado = True

        except Exception as e:
            automation.log(f"Error: {str(e)}")
            self.root.after(0, lambda: messagebox.showerror("Error", str(e)))
        finally:
            self.root.after(0, lambda: self._fin_conexion(conectado))

    def _fin_conexion(self, conectado):
        """En el hilo de la interfaz: lista los eventos y libera los botones."""
        self.conectado = conectado
        if conectado:
            self.get_events()  # Deja el DOM del dashboard leído antes de habilitar nada
        self._set_ocupado(False)
    
    def get_events(self):
        """Obtiene y muestra los eventos disponibles"""
        self.event_listbox.delete(0, tk.END)
        self.available_events = self.automation.get_available_events()
        
        if self.available_events:
            for event in self.available_events:
                self.event_listbox.insert(tk.END, f"{event['name']} (ID: {event['id']})")

            self.automation.log(f"✓ {len(self.available_events)} eventos encontrados")
            self.automation.log("Seleccioná un evento y dale a 'Iniciar Emisión Nominados', 'Iniciar Emisión Innominados' o 'Crear Template Sheet'")
        else:
            messagebox.showwarning("Advertencia", "No se encontraron eventos")
        self._set_ocupado(self.ocupado)
    
    def start_processing(self):
        """Inicia el procesamiento de tickets"""
        selection = self.event_listbox.curselection()
        if not selection:
            messagebox.showerror("Error", "Seleccioná un evento primero")
            return
        
        selected_index = selection[0]
        selected_event = self.available_events[selected_index]
        if self.ocupado:
            return
        self.automation.selected_event = selected_event
        self._set_ocupado(True)

        thread = threading.Thread(target=self._process_thread, 
                                 args=(selected_event,))
        thread.daemon = True
        thread.start()
    
    def _process_thread(self, selected_event):
        """Thread de procesamiento"""
        try:
            # Ir a la página de emisión del evento
            self.automation._navigate_to_sale_page()

            # Procesar tickets nominados
            self.automation.process_nominadas()

            self.root.after(0, lambda: messagebox.showinfo("Éxito", "Procesamiento completado. Revisá el log para ver el resumen."))

        except Exception as e:
            self.automation.log(f"Error crítico: {str(e)}")
            self.root.after(0, lambda: messagebox.showerror("Error", f"Error crítico: {str(e)}"))
        finally:
            self.root.after(0, lambda: self._set_ocupado(False))

    def start_processing_innominados(self):
        """Inicia el procesamiento de tickets innominados"""
        selection = self.event_listbox.curselection()
        if not selection:
            messagebox.showerror("Error", "Seleccioná un evento primero")
            return

        selected_index = selection[0]
        selected_event = self.available_events[selected_index]
        if self.ocupado:
            return
        self.automation.selected_event = selected_event
        self._set_ocupado(True)

        thread = threading.Thread(target=self._process_thread_innominados,
                                 args=(selected_event,))
        thread.daemon = True
        thread.start()

    def _process_thread_innominados(self, selected_event):
        """Thread de procesamiento de innominados"""
        try:
            # Ir a la página de emisión del evento
            self.automation._navigate_to_sale_page()

            # Procesar tickets INNOMINADOS
            self.automation.process_innominadas()

            self.root.after(0, lambda: messagebox.showinfo("Éxito", "Procesamiento de innominados completado. Revisá el log para ver el resumen."))

        except Exception as e:
            self.automation.log(f"Error crítico innominados: {str(e)}")
            self.root.after(0, lambda: messagebox.showerror("Error", f"Error crítico: {str(e)}"))
        finally:
            self.root.after(0, lambda: self._set_ocupado(False))

    def create_template_dialog(self):
        """Show dialog to create a Google Sheet template for the selected event"""
        selection = self.event_listbox.curselection()
        if not selection:
            messagebox.showerror("Error", "Seleccioná un evento primero")
            return

        selected_index = selection[0]
        selected_event = self.available_events[selected_index]

        # Ask for sheet name
        from tkinter import simpledialog
        sheet_name = simpledialog.askstring(
            "Nombre del Template",
            f"Nombre para el Google Sheet:\n(Evento: {selected_event['name']})",
            initialvalue=f"BuenaLive - {selected_event['name']}",
            parent=self.root
        )
        if not sheet_name:
            return

        if self.ocupado:
            return
        self._set_ocupado(True)
        self.automation.log(f"\nCreando template para '{selected_event['name']}'...")

        thread = threading.Thread(
            target=self._create_template_thread,
            args=(selected_event, sheet_name))
        thread.daemon = True
        thread.start()

    def _create_template_thread(self, selected_event, sheet_name):
        """Thread for template creation"""
        try:
            # Navigate to the event's sale page to extract options
            self.automation.selected_event = selected_event
            self.automation._navigate_to_sale_page()

            # Extract dropdown options from the page
            event_options = self.automation.extract_event_options()
            if not event_options:
                self.root.after(0, lambda: messagebox.showerror("Error", "No se pudieron extraer las opciones del evento"))
                return

            # Prepare the staging template and get /copy URL
            copy_url = self.automation.create_sheet_template(sheet_name, event_options)

            if copy_url:
                def show_success():
                    import webbrowser
                    response = messagebox.askyesno(
                        "Template Listo",
                        f"Template preparado con los dropdowns del evento.\n\n"
                        f"Se va a abrir un link para que hagas una copia en tu Google Drive.\n\n"
                        f"¿Abrir ahora?"
                    )
                    if response:
                        webbrowser.open(copy_url)
                self.root.after(0, show_success)
            else:
                self.root.after(0, lambda: messagebox.showerror("Error", "No se pudo preparar el template"))

        except Exception as e:
            self.automation.log(f"Error creando template: {str(e)}")
            self.root.after(0, lambda: messagebox.showerror("Error", f"Error creando template: {str(e)}"))
        finally:
            self.root.after(0, lambda: self._set_ocupado(False))

    def check_for_updates_silently(self):
        """Check for updates on startup without blocking UI"""
        def check():
            try:
                update_available, latest_version = updater.check_for_updates()
                if update_available:
                    # Show non-intrusive notification
                    self.root.after(0, self._show_startup_update_notification, latest_version)
            except Exception:
                # Fail silently on startup check
                pass

        thread = threading.Thread(target=check, daemon=True)
        thread.start()

    def _show_startup_update_notification(self, latest_version):
        """Show update notification from startup check"""
        self.update_status_label.config(
            text=f"¡Nueva versión {latest_version} disponible! Click en 'Buscar actualizaciones'"
        )
        # Optionally show dialog (less intrusive than auto-download)
        response = messagebox.askyesno(
            "Actualización disponible",
            f"Nueva versión {latest_version} disponible.\n"
            f"Versión actual: {__version__}\n\n"
            f"¿Abrir página de descarga?",
            icon='info'
        )
        if response:
            updater.open_download_page()
            self.update_status_label.config(
                text=f"Descargá v{latest_version} desde tu navegador"
            )

    def check_for_updates_ui(self):
        """Check for updates from the UI"""
        self.check_updates_button.config(state="disabled")
        self.update_status_label.config(text="Verificando actualizaciones...")
        self.update_progress.pack(pady=5)
        self.update_progress.start(10)

        thread = threading.Thread(target=self._check_updates_thread)
        thread.daemon = True
        thread.start()

    def _check_updates_thread(self):
        """Thread for checking updates"""
        try:
            update_available, latest_version = updater.check_for_updates()

            if update_available:
                self.root.after(0, self._show_update_dialog, latest_version)
            else:
                self.root.after(0, self._no_update_available)

        except Exception as e:
            self.root.after(0, self._update_error, str(e))

    def _show_update_dialog(self, latest_version):
        """Show dialog when update is available"""
        self.update_progress.stop()
        self.update_progress.pack_forget()
        self.update_status_label.config(
            text=f"¡Nueva versión disponible: {latest_version}!"
        )
        self.check_updates_button.config(state="normal")

        response = messagebox.askyesno(
            "Actualización disponible",
            f"Nueva versión {latest_version} disponible.\n"
            f"Versión actual: {__version__}\n\n"
            f"¿Abrir página de descarga?"
        )

        if response:
            updater.open_download_page()
            self.update_status_label.config(
                text=f"Descargá v{latest_version} desde tu navegador"
            )

    def _no_update_available(self):
        """Handle no update available"""
        self.update_progress.stop()
        self.update_progress.pack_forget()
        self.update_status_label.config(text="La aplicación está actualizada")
        self.check_updates_button.config(state="normal")
        messagebox.showinfo("Sin actualizaciones", "Ya tenés la última versión instalada.")

    def _update_error(self, error_message):
        """Handle update check error"""
        self.update_progress.stop()
        self.update_progress.pack_forget()
        self.update_status_label.config(text="Error al verificar actualizaciones")
        self.check_updates_button.config(state="normal")
        messagebox.showerror(
            "Error",
            f"No se pudo verificar actualizaciones:\n{error_message}"
        )

    def run(self):
        def on_closing():
            if self.automation and self.automation.driver:
                self.automation.driver.quit()
            self.root.destroy()

        self.root.protocol("WM_DELETE_WINDOW", on_closing)
        self.root.mainloop()

if __name__ == "__main__":
    app = AutomationGUI()
    app.run()