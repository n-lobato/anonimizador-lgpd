"""Verificação final: procura na cópia gravada os dados originais que foram substituídos.

Não é uma segunda detecção: só confere se algum texto original de uma entidade ativa
(o nome, o CPF etc. exatamente como apareceram no documento) sobrou em algum lugar
do arquivo novo. No Word e no Excel a busca é feita em TODAS as partes do pacote,
inclusive as que o programa não trata, e por isso pega dado esquecido em lugar
inesperado. No PDF, olha a camada de texto e os metadados. Páginas que passaram por OCR
na análise podem também ser relidas na cópia gravada.

O resultado diz o tipo e a parte do arquivo, nunca o dado encontrado.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Callable
from unicodedata import normalize

from .deteccao.modelo import TIPOS_ALFANUMERICOS, descricao
from .formatos import Opcoes

PACOTES = {".docx", ".docm", ".xlsx", ".xlsm"}
TEXTO = {".txt", ".md", ".csv", ".log", ".srt", ".vtt"}
TAMANHO_MINIMO = 4  # formas curtas ("Ana") dariam alarme falso em qualquer texto


def _normalizar_ocr(texto: str) -> str:
    return " ".join(normalize("NFC", texto).casefold().split())


def _padroes(registro, *, ocr: bool = False) -> list[tuple[str, re.Pattern]]:
    r = []
    for e in registro.entidades.values():
        if not e.ativo:
            continue
        formas = {v for v in e.variantes.values() if v and len(v.strip()) >= TAMANHO_MINIMO}
        for forma in formas:
            if ocr:
                forma = _normalizar_ocr(forma)
            r.append((e.tipo, re.compile(r"(?<!\w)" + re.escape(forma.strip()) + r"(?!\w)")))
            digitos = re.sub(r"\D", "", forma)
            if e.tipo in TIPOS_ALFANUMERICOS and len(digitos) >= 6 and digitos != forma:
                r.append((e.tipo, re.compile(r"(?<!\d)" + digitos + r"(?!\d)")))
    return r


def _textos(caminho: Path) -> list[tuple[str, str]]:
    ext = caminho.suffix.lower()
    if ext in PACOTES:
        saida = []
        with zipfile.ZipFile(caminho) as z:
            for nome in z.namelist():
                if nome.lower().endswith((".xml", ".rels", ".vml", ".txt")):
                    saida.append((nome, z.read(nome).decode("utf-8", errors="ignore")))
        return saida
    if ext == ".pdf":
        from .formatos.pdf import fitz
        f = fitz()
        doc = f.open(str(caminho))
        try:
            saida = [(f"página {i + 1}", pg.get_text()) for i, pg in enumerate(doc)]
            saida.append(("metadados", " ".join(str(v) for v in (doc.metadata or {}).values() if v)))
            saida.append(("metadados XMP", doc.get_xml_metadata() or ""))
            return saida
        finally:
            doc.close()
    if ext in TEXTO:
        return [("texto", caminho.read_text(encoding="utf-8", errors="ignore"))]
    return []


def procurar(caminho: Path, registro) -> list[str]:
    """Avisos sobre dados originais que sobraram na cópia (lista vazia se nada sobrou)."""
    padroes = _padroes(registro)
    if not padroes:
        return []
    try:
        textos = _textos(Path(caminho))
    except Exception as e:
        return [f"A verificação final da cópia não pôde ser feita ({e})."]
    sobras: dict[str, set[str]] = {}
    for parte, texto in textos:
        for tipo, rx in padroes:
            if rx.search(texto):
                sobras.setdefault(descricao(tipo), set()).add(parte)
    if not sobras:
        return []
    detalhe = "; ".join(f"{tipo} em {', '.join(sorted(partes)[:3])}"
                        + (" e outras partes" if len(partes) > 3 else "")
                        for tipo, partes in sorted(sobras.items()))
    return [f"ATENÇÃO: a verificação final encontrou na cópia dado(s) que deveriam ter sido "
            f"substituídos ({detalhe}). Confira o arquivo antes de compartilhar."]


def procurar_pdf_ocr(caminho: Path, registro, opcoes: Opcoes, paginas: list[int],
                     cancelado: Callable[[], bool] | None = None) -> list[str]:
    """Procura dados já identificados no OCR dos pixels da cópia, página a página."""
    from .formatos.pdf import fitz, reler_pagina_ocr

    padroes = _padroes(registro, ocr=True)
    if not paginas or not padroes:
        return []
    avisos = []
    try:
        with fitz().open(str(caminho)) as doc:
            for i in paginas:
                if cancelado and cancelado():
                    avisos.append("ATENÇÃO: releitura final por OCR interrompida. Confira a cópia visualmente.")
                    break
                try:
                    texto = _normalizar_ocr(reler_pagina_ocr(doc[i], opcoes))
                except Exception:
                    avisos.append(f"ATENÇÃO: não foi possível reler a página {i + 1} por OCR. "
                                  "Confira a cópia visualmente.")
                    continue
                if not texto:
                    avisos.append(f"ATENÇÃO: a releitura final por OCR não retornou texto na página {i + 1}. "
                                  "Confira a cópia visualmente.")
                    continue
                tipos = sorted({descricao(tipo) for tipo, rx in padroes if rx.search(texto)})
                if tipos:
                    avisos.append(f"ATENÇÃO: a releitura final por OCR encontrou possível dado original na "
                                  f"página {i + 1} ({', '.join(tipos)}). Confira antes de compartilhar.")
    except Exception:
        avisos.append("ATENÇÃO: não foi possível reler a cópia do PDF por OCR. Confira a cópia visualmente.")
    return avisos
