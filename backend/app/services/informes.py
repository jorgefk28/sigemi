"""Results report compilation and storage (UCE-DIAG-04 paso 7; feature 08 S1).

The PDF is compiled with ``fpdf2`` (pure Python, A1) and written under
``settings.informes_dir`` — ``backend/storage/informes`` by default,
replaceable by any external volume. ``ruta_archivo`` keeps the relative
file name and ``hash_archivo`` the SHA-256 of the binary, so every
download can re-verify integrity before delivery (level 3
``informe_resultados``).
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, settings
from app.db.base import utcnow
from app.models.access import Profesional
from app.models.clinical import (
    AnalisisMicologico,
    FichaClinica,
    InformeResultados,
    Paciente,
)
from app.services.analisis import etiqueta_hallazgo, serializar_uno


class ErrorDeInforme(Exception):
    """A stored report cannot be delivered (missing or corrupt)."""


def _dir_informes() -> Path:
    """Resolve ``settings.informes_dir`` against the backend directory."""
    configurado = Path(settings.informes_dir)
    if configurado.is_absolute():
        return configurado
    return BACKEND_DIR / configurado


def ruta_de_informe(informe: InformeResultados) -> Path:
    """The absolute path of a stored report (single resolution point)."""
    return _dir_informes() / Path(informe.ruta_archivo).name


def generar_informe(db: Session, analisis: AnalisisMicologico) -> InformeResultados:
    """Compile the results PDF, store it and create its row (S1).

    The row is created in the caller's transaction: the same commit that
    marks the analysis ``validado`` also persists the report. The file
    name is unique per analysis, and validation only happens once.
    """
    datos = _datos_del_analisis(db, analisis)
    contenido = _renderizar_pdf(datos)

    destino = _dir_informes() / f"informe-{analisis.id}.pdf"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(contenido)

    fila = InformeResultados(
        analisis_id=analisis.id,
        ruta_archivo=destino.name,
        fecha_generacion=utcnow(),
        hash_archivo=hashlib.sha256(contenido).hexdigest(),
    )
    db.add(fila)
    db.flush()
    return fila


def leer_informe(informe: InformeResultados) -> bytes:
    """Read a stored report, verifying its integrity hash before delivery.

    Raises:
        ErrorDeInforme: when the file is missing or its SHA-256 no longer
            matches ``hash_archivo``; the caller answers ``500`` with the
            Spanish detail of this exception.
    """
    ruta = ruta_de_informe(informe)
    if not ruta.is_file():
        raise ErrorDeInforme(
            "El archivo del informe no está disponible; contacte al laboratorio"
        )
    contenido = ruta.read_bytes()
    if hashlib.sha256(contenido).hexdigest() != informe.hash_archivo:
        raise ErrorDeInforme(
            "El archivo del informe no pasó la verificación de integridad; "
            "contacte al laboratorio"
        )
    return contenido


def _datos_del_analisis(db: Session, analisis: AnalisisMicologico) -> dict[str, object]:
    """Everything the report prints, resolved through the shared serializer."""
    datos = serializar_uno(db, analisis)
    ficha = db.get(FichaClinica, analisis.ficha_clinica_id)
    paciente = db.get(Paciente, ficha.paciente_id)
    responsable = db.get(Profesional, analisis.profesional_responsable_id)
    validador = (
        db.get(Profesional, analisis.profesional_validador_id)
        if analisis.profesional_validador_id
        else None
    )
    hallazgos = [
        (etiqueta_hallazgo(fila.tipo_hallazgo), fila.dato)
        for fila in datos["hallazgos"]
    ]
    return {
        "paciente_nombre": datos["paciente_nombre"],
        "paciente_apellido": datos["paciente_apellido"],
        "paciente_dni": datos["paciente_dni"],
        "numero_registro": paciente.numero_registro,
        "obra_social": paciente.obra_social or "No informada",
        "tipo_analisis": datos["tipo_analisis_nombre"],
        "tipo_muestra": datos["tipo_muestra_nombre"],
        "hallazgos": hallazgos,
        "responsable": datos["profesional_responsable_nombre"] or "",
        "responsable_matricula": responsable.matricula if responsable else "",
        "validador": datos["profesional_validador_nombre"] or "",
        "validador_matricula": validador.matricula if validador else "",
        "fecha_creacion": datos["fecha_creacion"],
        "fecha_validacion": datos["fecha_validacion"],
    }


def _fecha(valor: datetime | None) -> str:
    if valor is None:
        return "Pendiente"
    return valor.strftime("%d/%m/%Y %H:%M")


#: Typographic glyphs that have no latin-1 equivalent, mapped to safe ASCII.
_TRANSLITERACION = str.maketrans(
    {
        "\u201c": '"',  # left double quotation mark
        "\u201d": '"',  # right double quotation mark
        "\u2018": "'",  # left single quotation mark
        "\u2019": "'",  # right single quotation mark
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
        "\u2026": "...",  # horizontal ellipsis
        "\u2022": "-",  # bullet
        "\u2265": ">=",  # greater-than or equal (clinical thresholds)
        "\u2264": "<=",  # less-than or equal
        "\u00a0": " ",  # no-break space
        "\u20ac": "EUR",  # euro sign
    }
)


def _texto_seguro(valor: object) -> str:
    """Transliterate free text to something Helvetica can encode.

    The core ``Helvetica`` font only covers latin-1: a typographic quote
    or dash in a patient name, a finding or the health insurance used to
    make the render raise before the validation commit (C3). Known glyphs
    map to their ASCII equivalent and anything else outside latin-1 is
    replaced, so the report never fails on user-provided text.
    """
    texto = "" if valor is None else str(valor)
    texto = texto.translate(_TRANSLITERACION)
    return texto.encode("latin-1", errors="replace").decode("latin-1")


def _renderizar_pdf(datos: dict[str, object]) -> bytes:
    """Lay out the report as a one-column A4 document."""
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    def linea(texto: str, estilo: str = "", tamano: int = 11) -> None:
        pdf.set_font("Helvetica", estilo, tamano)
        pdf.multi_cell(
            0, text=_texto_seguro(texto), new_x=XPos.LMARGIN, new_y=YPos.NEXT
        )

    def seccion(titulo: str) -> None:
        pdf.ln(2)
        linea(titulo, estilo="B", tamano=12)

    linea("SIGEMI - Informe de Resultados", estilo="B", tamano=15)

    seccion("Datos del paciente")
    linea(f"Nombre: {datos['paciente_nombre']} {datos['paciente_apellido']}")
    linea(f"DNI: {datos['paciente_dni']}")
    linea(f"Número de registro: {datos['numero_registro']}")
    linea(f"Obra social: {datos['obra_social']}")

    seccion("Análisis")
    linea(f"Tipo de análisis: {datos['tipo_analisis']}")
    linea(f"Tipo de muestra: {datos['tipo_muestra']}")
    linea(f"Fecha de creación: {_fecha(datos['fecha_creacion'])}")
    linea(f"Fecha de validación: {_fecha(datos['fecha_validacion'])}")

    seccion("Hallazgos")
    hallazgos = datos["hallazgos"] or []
    if not hallazgos:
        linea("Sin hallazgos registrados")
    for etiqueta, dato in hallazgos:
        linea(f"- {etiqueta}: {dato}")

    seccion("Profesionales")
    linea(
        f"Responsable: {datos['responsable']} (matrícula {datos['responsable_matricula']})"
    )
    if datos["validador"]:
        linea(
            f"Validador: {datos['validador']} (matrícula {datos['validador_matricula']})"
        )

    return bytes(pdf.output())
