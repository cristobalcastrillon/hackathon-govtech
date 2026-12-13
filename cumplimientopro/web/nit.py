"""NIT colombiano: separar el dígito de verificación (DV) y calcularlo como la DIAN.

Los documentos y el OCR traen el NIT de muchas formas: "901.928.149-0", "901928149 0",
"9019281490", "NIT: 901928149". Aquí todas se reducen al NIT sin DV, que es lo que
se guarda y se compara.
"""
import re

# Pesos de la DIAN, del dígito de la derecha hacia la izquierda
_PESOS = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)


def calcular_dv(nit: str) -> str:
    """Dígito de verificación de un NIT (solo dígitos, sin DV)."""
    digitos = re.sub(r"\D", "", str(nit or ""))
    if not digitos or len(digitos) > len(_PESOS):
        raise ValueError("NIT inválido")
    suma = sum(int(d) * p for d, p in zip(reversed(digitos), _PESOS))
    r = suma % 11
    return str(r if r in (0, 1) else 11 - r)


def separar_nit(valor, referencia: str = "") -> tuple:
    """Devuelve (nit_sin_dv, dv_o_vacío).

    El DV se reconoce si viene separado ("-0", " 0") o, pegado al final, si con él el
    número coincide con `referencia` + su DV, o si es un NIT de empresa de 9 dígitos
    (empieza por 8 o 9) seguido de su DV correcto.
    """
    texto = str(valor or "").strip().upper()
    texto = re.sub(r"^\s*N\.?\s*I\.?\s*T\.?\s*[:.#]?\s*", "", texto)
    m = re.match(r"^([\d.,\s]*\d)\s*[-–]\s*(\d)\s*$", texto)
    if m:
        return re.sub(r"\D", "", m.group(1)), m.group(2)
    m = re.match(r"^([\d.,]*\d)\s+(\d)\s*$", texto)          # "901928149 0"
    if m and len(re.sub(r"\D", "", m.group(1))) >= 6:
        return re.sub(r"\D", "", m.group(1)), m.group(2)
    digitos = re.sub(r"\D", "", texto)
    ref = re.sub(r"\D", "", str(referencia or ""))
    if ref and digitos == ref:
        return digitos, ""
    if ref and digitos[:-1] == ref and digitos[-1:] == calcular_dv(ref):
        return ref, digitos[-1]
    if len(digitos) == 10 and digitos[0] in "89" and digitos[-1] == calcular_dv(digitos[:-1]):
        return digitos[:-1], digitos[-1]
    return digitos, ""
