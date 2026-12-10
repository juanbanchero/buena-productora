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
