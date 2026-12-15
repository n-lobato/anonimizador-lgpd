"""Orquestra o fluxo: listar arquivos -> analisar -> (revisar) -> aplicar."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .config import Configuracao, Termos
from .deteccao.detector import Detector
from .residuos import procurar as procurar_residuos
from .residuos import procurar_pdf_ocr
from .formatos import EXTENSOES, NAO_SUPORTADOS, ErroFormato, extensao_saida, modulo_para
from .registro import Registro, Substituidor

PASTA_RELATORIO = "Relatório de-para (NÃO COMPARTILHAR)"

PASTA_SAIDA_PADRAO = "anonimizados"
Progresso = Callable[[int, int, str], None]


@dataclass
class Arquivo:
    caminho: Path
    raiz: Path | None = None  # pasta arrastada (para manter a estrutura na saída)
    texto: str = ""
    cache: object = None
    avisos: list[str] = field(default_factory=list)
    erro: str = ""
    saida: Path | None = None
    status: str = "pendente"

    @property
    def chave(self) -> str:
        return str(self.caminho)


def _mensagem_erro(e: Exception) -> str:
    """Erros que não são do próprio programa, em linguagem de quem usa."""
    from .formatos.limites import explicar_xml
    tipo = f"{type(e).__module__}.{type(e).__name__}"
    texto = str(e)
    if explicar_xml(e):
        return explicar_xml(e)
    if "XMLSyntaxError" in tipo or "ParseError" in tipo:
        return "arquivo corrompido: o conteúdo interno não pôde ser lido."
    if isinstance(e, MemoryError):
        return "o arquivo exigiu mais memória do que o computador tem disponível."
    return f"erro inesperado: {texto}"


def _e_atalho(caminho: Path) -> bool:
    try:
        return caminho.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(caminho))
    except OSError:
        return True


def _varrer(raiz: Path, subpastas: bool):
    """Arquivos da pasta, sem seguir atalhos (link simbólico ou junção do Windows), que podem
    apontar para fora dela ou formar laços. Cada atalho encontrado gera um None."""
    for atual, pastas, nomes in os.walk(raiz, followlinks=False):
        base = Path(atual)
        for nome in list(pastas):
            if _e_atalho(base / nome):
                pastas.remove(nome)
                yield None
        if not subpastas:
            pastas.clear()
        for nome in nomes:
            f = base / nome
            if _e_atalho(f):
                yield None
            elif f.is_file():
                yield f


def listar_arquivos(entradas: list[str | Path], incluir_subpastas: bool = True,
                    sufixo: str = "_anonimizado") -> tuple[list[Arquivo], list[str]]:
    """Expande pastas e filtra extensões. Devolve (arquivos, mensagens de ignorados)."""
    arquivos: list[Arquivo] = []
    ignorados: list[str] = []
    vistos: set[str] = set()

    def adicionar(p: Path, raiz: Path | None):
        k = str(p.resolve()).lower()
        if k in vistos:
            return
        ext = p.suffix.lower()
        if p.stem.endswith(sufixo) or p.name.startswith("~$") or p.name.startswith("relatorio_anonimizacao_"):
            return
        if ext in EXTENSOES:
            vistos.add(k)
            arquivos.append(Arquivo(p, raiz))
        elif ext in NAO_SUPORTADOS:
            ignorados.append(f"{p.name}: {NAO_SUPORTADOS[ext]}")

    for e in entradas:
        p = Path(e)
        if p.is_dir():
            itens = list(_varrer(p, incluir_subpastas))
            atalhos = itens.count(None)
            for f in sorted(f for f in itens if f is not None):
                if PASTA_SAIDA_PADRAO not in f.relative_to(p).parts[:-1] \
                        and PASTA_RELATORIO not in f.relative_to(p).parts[:-1] \
                        and not any(parte.startswith(".") for parte in f.relative_to(p).parts):
                    adicionar(f, p)
            if atalhos:
                ignorados.append(f"{p.name}: {atalhos} atalho(s) para outros lugares (links simbólicos ou "
                                 "junções) não foram seguidos; adicione esses arquivos diretamente, se quiser.")
        elif p.is_file():
            adicionar(p, None)
        else:
            ignorados.append(f"{p}: não encontrado")
    return arquivos, ignorados


def caminho_saida(arq: Arquivo, cfg: Configuracao) -> Path:
    ext = extensao_saida(arq.caminho.suffix)
    nome = f"{arq.caminho.stem}{cfg.sufixo}{ext}"
    if cfg.pasta_saida:
        base = Path(cfg.pasta_saida)
        if arq.raiz is not None:
            rel = arq.caminho.parent.relative_to(arq.raiz)
            base = base / arq.raiz.name / rel
    else:
        base = arq.caminho.parent / PASTA_SAIDA_PADRAO
    base.mkdir(parents=True, exist_ok=True)
    destino = base / nome
    n = 2
    while destino.exists():
        destino = base / f"{arq.caminho.stem}{cfg.sufixo} ({n}){ext}"
        n += 1
    return destino


class Sessao:
    def __init__(self, cfg: Configuracao, termos: Termos):
        self.cfg = cfg
        self.termos = termos
        self.registro = Registro(por_arquivo=not cfg.codigos_globais)
        self.registro.protegidos += list(termos.nunca)
        self.arquivos: list[Arquivo] = []
        self.ignorados: list[str] = []

    @property
    def textos(self) -> dict[str, str]:
        return {a.chave: a.texto for a in self.arquivos if not a.erro}

    def carregar(self, entradas: list[str | Path]) -> None:
        self.arquivos, self.ignorados = listar_arquivos(entradas, self.cfg.incluir_subpastas, self.cfg.sufixo)

    def analisar(self, progresso: Progresso | None = None, cancelado: Callable[[], bool] | None = None) -> None:
        detector = Detector(set(self.cfg.tipos) | {"TERMO"}, self.termos.sempre, self.termos.nunca)
        opcoes = self.cfg.opcoes_formato()
        total = len(self.arquivos)
        for i, arq in enumerate(self.arquivos):
            if cancelado and cancelado():
                break
            if progresso:
                progresso(i, total, f"Analisando {arq.caminho.name}")
            mod = modulo_para(arq.caminho.suffix)
            try:
                ext = mod.extrair(str(arq.caminho), opcoes)
                arq.texto, arq.cache, arq.avisos = ext.texto, ext.cache, list(ext.avisos)
                juntar = getattr(mod, "JUNTAR_LINHAS", False)
                for achado in detector.detectar(arq.texto, juntar_linhas=juntar):
                    self.registro.registrar(achado, arq.chave)
                arq.status = "analisado"
            except ErroFormato as e:
                arq.erro, arq.status = str(e), "erro"
            except Exception as e:  # nunca derrubar o lote inteiro por um arquivo
                arq.erro, arq.status = _mensagem_erro(e), "erro"
        self.registro.consolidar_nomes(self.textos)
        self.registro.recontar(self.textos)
        self.registro.descartar_sem_ocorrencias()
        self.registro.numerar()
        if progresso:
            progresso(total, total, "Análise concluída")

    def aplicar(self, progresso: Progresso | None = None, cancelado: Callable[[], bool] | None = None) -> None:
        self.registro.numerar()
        opcoes = self.cfg.opcoes_formato()
        validos = [a for a in self.arquivos if not a.erro]
        for i, arq in enumerate(validos):
            if cancelado and cancelado():
                break
            if progresso:
                progresso(i, len(validos), f"Gravando {arq.caminho.name}")
            mod = modulo_para(arq.caminho.suffix)
            subst = Substituidor(self.registro, self.registro.escopo(arq.chave), self.termos.nunca)
            destino = caminho_saida(arq, self.cfg)
            try:
                arq.avisos += mod.anonimizar(str(arq.caminho), str(destino), subst, opcoes, arq.cache)
                arq.saida, arq.status = destino, "anonimizado"
                arq.avisos += procurar_residuos(destino, self.registro)
                if destino.suffix.lower() == ".pdf" and opcoes.ocr and arq.cache:
                    paginas = [j for j, pagina in enumerate(arq.cache) if pagina.ocr]
                    if paginas:
                        if progresso:
                            progresso(i, len(validos), f"Conferindo OCR em {arq.caminho.name}")
                        arq.avisos += procurar_pdf_ocr(destino, self.registro, opcoes, paginas, cancelado)
            except ErroFormato as e:
                arq.erro, arq.status = str(e), "erro"
                destino.unlink(missing_ok=True)
            except Exception as e:
                arq.erro, arq.status = _mensagem_erro(e), "erro"
                destino.unlink(missing_ok=True)
            arq.cache = None
        if progresso:
            progresso(len(validos), len(validos), "Concluído")

    def pasta_relatorio(self) -> Path | None:
        """Onde gravar o relatório de-para, que tem os dados ORIGINAIS.

        Nunca dentro de uma pasta de saída: é ela que o usuário costuma compactar e
        enviar. Vai para uma subpasta ao lado dos originais, que já são sigilosos, ou,
        se isso cair dentro de uma saída, para a pasta de configurações do programa.
        """
        feitos = [a for a in self.arquivos if a.saida]
        if not feitos:
            return None
        saidas = {a.saida.parent.resolve() for a in feitos}
        if self.cfg.pasta_saida:
            saidas.add(Path(self.cfg.pasta_saida).resolve())
        originais = sorted({a.caminho.parent.resolve() for a in feitos})
        try:
            base = Path(os.path.commonpath([str(p) for p in originais]))
        except ValueError:  # discos diferentes no Windows
            base = originais[0]
        destino = base / PASTA_RELATORIO
        if any(s == destino or s in destino.parents for s in saidas):
            from .config import pasta_config
            destino = pasta_config() / "relatorios"
        return destino
