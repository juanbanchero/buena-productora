"""
Cómo se elige, en los desplegables del POS de BuenaLive, la opción que pide
una fila de la planilla (Sector y Valor/tarifa).

Vive aparte de main.py para poder testearlo sin Selenium ni Google.

Reglas, en orden:

1. Se compara texto NORMALIZADO, no bytes: espacios duros (NBSP, el que pone
   el POS después de "$" y que viaja cuando alguien copia desde la web),
   espacios de ancho cero, espacios dobles, mayúsculas y tildes no cuentan.
   Dos celdas que se ven iguales tienen que dar lo mismo.
2. Coincidencia exacta (normalizada) siempre gana. "Vip Stage" elige
   "Vip Stage" aunque exista "Mesas Vip Stage".
3. Si no hay exacta, se acepta UNA sola candidata. Si hay cero o varias, no se
   adivina: se devuelve un error con las opciones válidas. Nunca se cae en
   "la primera opción", porque eso emite en el sector o la tarifa equivocada.
"""

import re
import unicodedata
from datetime import datetime

# ---------------------------------------------------------------------------
# Dónde están los desplegables en la página de venta del POS
# ---------------------------------------------------------------------------
# El POS migró su frontend (deploy del 20-25/12/2026, Headless UI v1 -> v2) y
# cambió tres cosas que la ticketera daba por fijas:
#
#   1. El botón de un desplegable dejó de tener id "headlessui-listbox-button-…":
#      ahora su id es el nombre del campo ("items.0.show", "items.0.sector",
#      "holders.0.documentType").
#   2. Las opciones dejaron de ser <li>: son <div role="option">.
#   3. La opción del combobox de tarifa elige en "mousedown", no en "click".
#
# Por eso los botones se buscan por el rol ARIA que pone Headless UI (no por el
# id) y las opciones por role="option" (no por la etiqueta). Los ids viejos
# quedan como respaldo. El botón del combobox de tarifa también tiene
# aria-haspopup="listbox": se excluye de los desplegables.
XPATH_BOTON_DESPLEGABLE = (
    "//button[(@aria-haspopup='listbox' or contains(@id, 'headlessui-listbox-button'))"
    " and not(contains(@id, 'headlessui-combobox'))]")
# Ojo con el guion final: "headlessui-listbox-option-" es una opción;
# "headlessui-listbox-options-" es el contenedor de todas.
XPATH_OPCION_DESPLEGABLE = (
    "//*[(@role='option' or contains(@id, 'headlessui-listbox-option-'))"
    " and not(contains(@id, 'headlessui-combobox'))]")
XPATH_BOTON_TARIFA = "//button[contains(@id, 'headlessui-combobox-button')]"
XPATH_OPCION_TARIFA = "//*[contains(@id, 'headlessui-combobox-option-')]"

# Campo del formulario del POS de cada desplegable y su posición histórica
# (la que usaba la ticketera cuando los ids no decían nada).
CAMPO_FUNCION = ('show', 0)
CAMPO_SECTOR = ('sector', 1)
CAMPO_TIPO_DOCUMENTO = ('documentType', -1)

_ID_DE_CAMPO = re.compile(r'^[A-Za-z_]\w*(\.\w+)+$')  # "items.0.show"


def ubicar_desplegable(ids, campo, posicion):
    """Índice, dentro de los botones de desplegable de la página (`ids` son sus
    atributos id, en orden), del desplegable `campo` ('show', 'sector',
    'documentType'). None si la página no tiene ese desplegable.

    1. Si algún id nombra el campo ("items.0.sector"), es ese. No depende del
       orden ni de cuántos desplegables haya.
    2. Si los ids no nombran campos (POS viejo, "headlessui-listbox-button-:r1:"),
       vale la posición histórica.
    3. Si los ids nombran campos y ninguno es el buscado, el desplegable no
       está (evento con calendario o con mapa de butacas): None. Nunca se usa
       la posición en ese caso, porque sería abrir OTRO desplegable.
    """
    for i, id_ in enumerate(ids):
        if id_ == campo or id_.endswith('.' + campo):
            return i
    if any(_ID_DE_CAMPO.match(id_) for id_ in ids):
        return None
    if -len(ids) <= posicion < len(ids):
        return posicion % len(ids)
    return None


# ---------------------------------------------------------------------------
# Función (fecha y hora)
# ---------------------------------------------------------------------------
_FORMATOS_FECHA = [
    # Día primero (Argentina / Windows en español)
    "%d/%m/%Y, %I:%M %p",      # "22/11/2025, 4:00 PM"
    "%d/%m/%Y, %I:%M%p",       # "22/11/2025, 4:00PM"
    "%d/%m/%Y, %H:%M",         # "22/11/2025, 16:00" (reloj de 24 h)
    # Mes primero (inglés de EE.UU.)
    "%m/%d/%Y, %I:%M %p",
    "%m/%d/%Y, %I:%M%p",
    # ISO
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    # Otros separadores
    "%d-%m-%Y, %I:%M %p",
    "%m-%d-%Y, %I:%M %p",
]


def normalizar_fecha(texto):
    """Forma canónica "MM/DD/YYYY, H:MM AM" de una función, venga como venga:
    "5/1/2027, 7:00 p.m." (planilla), "5/1/2027, 7:00\u202fp.\u00a0m." (Chrome en
    español, con espacios angostos y duros), "5/1/2027, 19:00". Si no es una
    fecha reconocible devuelve el texto con los espacios y el a.m./p.m.
    normalizados, para poder comparar igual (p. ej. "Noche 1 (5/1/2027, 7:00 PM)").
    """
    if not texto or not isinstance(texto, str):
        return texto
    s = texto.translate(_INVISIBLES)
    s = re.sub(r'[\u00a0\u2009\u202f\s]+', ' ', s).strip()
    # "p. m." / "p.m." / "pm" -> "PM"
    s = re.sub(r'(?i)\b([ap])\.\s?m\.', lambda m: m.group(1).upper() + 'M', s)
    s = re.sub(r'(?i)(?<![A-Za-z])([ap])m\b', lambda m: m.group(1).upper() + 'M', s)

    for formato in _FORMATOS_FECHA:
        try:
            dt = datetime.strptime(s, formato)
        except ValueError:
            continue
        salida = dt.strftime("%m/%d/%Y, %I:%M %p").upper()
        return re.sub(r', 0(\d:\d{2} [AP]M)', r', \1', salida)
    return re.sub(r', 0(\d:\d{2} [AP]M)', r', \1', s)


def fechas_coinciden(a, b):
    """True si dos textos de función son el mismo día y hora."""
    if not a or not b:
        return False
    if a.strip() == b.strip():
        return True
    na, nb = normalizar_fecha(a), normalizar_fecha(b)
    return na == nb or na.upper() == nb.upper()


def elegir_funcion(valor_sheet, opciones):
    """Índice en `opciones` de la función que pide la planilla. Sin valor en la
    planilla se usa la primera (comportamiento de siempre). Si no coincide
    ninguna, o coinciden varias, SeleccionError: no se adivina."""
    if not opciones:
        raise SeleccionError("el POS no muestra funciones para este evento")
    if not normalizar(valor_sheet):
        return 0
    coinciden = [i for i, o in enumerate(opciones) if fechas_coinciden(str(valor_sheet), o)]
    if len(coinciden) == 1:
        return coinciden[0]
    if not coinciden:
        raise SeleccionError(
            f"Función '{valor_sheet}' no existe. Opciones: {' | '.join(opciones)}")
    raise SeleccionError(
        f"Función '{valor_sheet}' es ambigua: "
        f"{' | '.join(opciones[i] for i in coinciden)}")

# Caracteres invisibles que aparecen al copiar/pegar desde la web o Sheets.
_INVISIBLES = dict.fromkeys(map(ord, '​‌‍⁠﻿­'))


class SeleccionError(Exception):
    """La fila no se puede resolver a una única opción del desplegable."""


def normalizar(texto):
    """Forma canónica para comparar textos de la planilla con los del POS."""
    if texto is None:
        return ''
    s = str(texto).translate(_INVISIBLES)
    # NFKD: NBSP / espacio fino / espacio angosto -> espacio común, y separa
    # las tildes para poder sacarlas.
    s = unicodedata.normalize('NFKD', s)
    s = ''.join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r'\s+', ' ', s).strip()
    return s.casefold()


def elegir_sector(valor_sheet, opciones):
    """Índice en `opciones` del sector que pide la planilla.

    Exacta primero; si no, la única opción que contiene todas las palabras del
    valor (p. ej. "General" -> "Campo General"). Cero o varias: SeleccionError.
    """
    buscado = normalizar(valor_sheet)
    if not buscado:
        raise SeleccionError("la fila no tiene Sector")
    normalizadas = [normalizar(o) for o in opciones]

    exactas = [i for i, o in enumerate(normalizadas) if o == buscado]
    if len(exactas) == 1:
        return exactas[0]
    if len(exactas) > 1:
        raise SeleccionError(f"Sector '{valor_sheet}' aparece repetido en el POS")

    palabras = buscado.split(' ')
    candidatas = [i for i, o in enumerate(normalizadas)
                  if all(p in o.split(' ') for p in palabras)]
    if len(candidatas) == 1:
        return candidatas[0]
    if not candidatas:
        raise SeleccionError(
            f"Sector '{valor_sheet}' no existe. Opciones: {', '.join(opciones)}")
    raise SeleccionError(
        f"Sector '{valor_sheet}' es ambiguo: "
        f"{', '.join(opciones[i] for i in candidatas)}")


# "Cortesía - $ 0,00 + $ 0,00" -> nombre, precio, cargo
_TARIFA = re.compile(
    r'^(?P<nombre>.*?)\s*-\s*\$?\s*(?P<precio>[\d.,]+)\s*(?:\+\s*\$?\s*(?P<cargo>[\d.,]+))?\s*$')


def _monto(texto):
    """'110.000,00' -> 110000.0 ; '0' -> 0.0 (formato argentino)."""
    if texto is None:
        return None
    t = texto.strip()
    if ',' in t:
        t = t.replace('.', '').replace(',', '.')
    elif re.fullmatch(r'\d{1,3}(\.\d{3})+', t):
        t = t.replace('.', '')
    try:
        return float(t)
    except ValueError:
        return None


def partir_tarifa(texto):
    """(nombre normalizado, precio, cargo). Precio/cargo None si no figuran."""
    n = normalizar(texto)
    m = _TARIFA.match(n)
    if not m:
        return n, None, None
    return m.group('nombre').strip(), _monto(m.group('precio')), _monto(m.group('cargo'))


def elegir_tarifa(valor_sheet, opciones):
    """Índice en `opciones` de la tarifa que pide la planilla.

    1. Exacta normalizada.
    2. Mismo nombre y mismos montos (tolera "$0", "0,00", "$ 0,00").
    3. Solo nombre (p. ej. "Cortesía"): vale si hay UNA tarifa con ese nombre.
       Si hay varias (p. ej. "Buena" paga y "Buena" $0) no se elige ninguna:
       elegir la paga en un lote de cortesías emite una entrada cobrada.
    """
    buscado = normalizar(valor_sheet)
    if not buscado:
        raise SeleccionError("la fila no tiene Valor")
    if not opciones:
        raise SeleccionError("el sector elegido no tiene tarifas en el POS")
    normalizadas = [normalizar(o) for o in opciones]

    exactas = [i for i, o in enumerate(normalizadas) if o == buscado]
    if len(exactas) == 1:
        return exactas[0]

    nombre, precio, cargo = partir_tarifa(valor_sheet)
    partes = [partir_tarifa(o) for o in opciones]
    mismo_nombre = [i for i, p in enumerate(partes) if p[0] == nombre]

    if precio is not None:
        candidatas = [i for i in mismo_nombre
                      if partes[i][1] == precio and (cargo is None or partes[i][2] == cargo)]
    else:
        candidatas = mismo_nombre

    if len(candidatas) == 1:
        return candidatas[0]
    if not candidatas:
        raise SeleccionError(
            f"Tarifa '{valor_sheet}' no existe en este sector. "
            f"Opciones: {' | '.join(opciones)}")
    raise SeleccionError(
        f"Tarifa '{valor_sheet}' es ambigua: "
        f"{' | '.join(opciones[i] for i in candidatas)}. Poné el valor completo")


def elegir_exacta(valor_sheet, opciones, nombre):
    """Índice de la única opción igual (normalizada) a `valor_sheet`. Para
    desplegables donde no se admite aproximar, como el tipo de documento."""
    buscado = normalizar(valor_sheet)
    if not buscado:
        raise SeleccionError(f"la fila no tiene {nombre}")
    exactas = [i for i, o in enumerate(opciones) if normalizar(o) == buscado]
    if len(exactas) == 1:
        return exactas[0]
    if not exactas:
        raise SeleccionError(
            f"{nombre} '{valor_sheet}' no existe. Opciones: {', '.join(opciones)}")
    raise SeleccionError(f"{nombre} '{valor_sheet}' aparece repetido en el POS")
