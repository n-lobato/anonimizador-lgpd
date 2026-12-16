"""Janela principal: arrastar e soltar, opções, progresso."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QDialog,
                               QFileDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QRadioButton, QScrollArea, QStyle, QVBoxLayout, QWidget)

from .. import AUTOR, NOME_APP, __version__
from ..config import carregar_config, carregar_termos, pasta_config, salvar_config, salvar_termos
from ..formatos import EXTENSOES
from ..formatos.ocr import ocr_disponivel, pasta_do_programa
from ..processador import Sessao
from ..relatorio import gerar
from .dialogos import DialogoTermos, DialogoTipos, aceito
from .revisao import DialogoRevisao
from .trabalhos import Trabalho

ESTILO_ZONA = """
QFrame#zona { border: 2px dashed #7a8ca8; border-radius: 10px; background: #f3f6fb; }
QFrame#zona[ativa="true"] { border-color: #1f5fbf; background: #e2ecfb; }
QLabel#zonaTitulo { font-size: 16px; font-weight: 600; color: #1f3864; }
QLabel#zonaSub { color: #4a5a75; }
"""


def abrir_no_sistema(caminho: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(caminho))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(caminho)])
        else:
            subprocess.Popen(["xdg-open", str(caminho)])
    except Exception:
        pass


def executando_elevado() -> bool:
    """True se o programa roda como administrador no Windows.

    Nesse caso o Windows bloqueia arrastar arquivos do Explorer (que roda sem
    elevação) para a janela, e não há como o programa contornar isso.
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:
        return False


AVISO_ELEVADO = ("O programa foi aberto como administrador. Nesse modo o Windows bloqueia "
                 "arrastar arquivos do Explorer para a janela. Use os botões \"Adicionar\" "
                 "ou feche o programa e abra de novo pelo menu Iniciar.")


class _ListaCompacta(QListWidget):
    """Lista com altura preferida pequena: o espaço que sobra vai para ela pelo stretch.

    Com a área de rolagem, o Qt usa a altura PREFERIDA de cada item (a da lista padrão é
    192 px) e, numa tela de notebook, o botão Anonimizar ia para fora da área visível."""

    def sizeHint(self) -> QSize:
        return QSize(400, 90)


class _RegistroCompacto(QPlainTextEdit):
    def sizeHint(self) -> QSize:
        return QSize(400, 70)


class ZonaSoltar(QFrame):
    def __init__(self, ao_clicar, parent=None):
        super().__init__(parent)
        self.setObjectName("zona")
        self.setMinimumHeight(96)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ao_clicar = ao_clicar
        t = self.titulo = QLabel("Arraste aqui arquivos ou pastas")
        t.setObjectName("zonaTitulo")
        s = self.sub = QLabel("Word (.docx), PDF (inclusive digitalizado), imagens, texto e Excel (.xlsx)\n"
                              "ou clique para escolher arquivos")
        s.setObjectName("zonaSub")
        for w in (t, s):
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
        s.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addStretch()
        lay.addWidget(t)
        lay.addWidget(s)
        lay.addStretch()

    def modo_sem_arrastar(self) -> None:
        self.titulo.setText("Clique aqui para escolher arquivos")
        self.sub.setText(AVISO_ELEVADO)

    def destacar(self, ativa: bool) -> None:
        self.setProperty("ativa", "true" if ativa else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, ev):
        self._ao_clicar()


class JanelaPrincipal(QMainWindow):
    def __init__(self, entradas_iniciais: list[str] | None = None):
        super().__init__()
        self.cfg = carregar_config()
        self.termos = carregar_termos()
        self.trabalho: Trabalho | None = None
        self.sessao: Sessao | None = None
        self.setWindowTitle(f"{NOME_APP} {__version__}")
        self._ajustar_a_tela()
        self.setAcceptDrops(True)
        icone = pasta_do_programa() / "assets" / "icone.ico"
        if icone.exists():
            self.setWindowIcon(QIcon(str(icone)))
        self._montar_menu()
        self._montar_tela()
        self.setStyleSheet(ESTILO_ZONA)
        from .. import config as _config
        if _config.MIGROU_RELATORIO:
            self._escrever("Novidade da versão 1.3.1: o relatório de-para, que tem os dados originais, "
                           "agora vem desligado e é gravado fora da pasta de saída. Se quiser usá-lo, "
                           "marque a opção de novo.")
        if executando_elevado():
            self.zona.modo_sem_arrastar()
            self._escrever("Aviso: " + AVISO_ELEVADO)
        if entradas_iniciais:
            self.adicionar(entradas_iniciais)

    # ------------------------------------------------------------------ tela
    def _montar_menu(self) -> None:
        m = self.menuBar()
        arq = m.addMenu("&Arquivo")
        for rotulo, acao in [("Adicionar arquivos...", self._escolher_arquivos),
                             ("Adicionar pasta...", self._escolher_pasta), (None, None),
                             ("Sair", self.close)]:
            if rotulo is None:
                arq.addSeparator()
                continue
            a = QAction(rotulo, self)
            a.triggered.connect(acao)
            if rotulo == "Sair":
                a.setMenuRole(QAction.MenuRole.QuitRole)  # no Mac vai para o menu do aplicativo
                a.setShortcut("Ctrl+Q")
            arq.addAction(a)
        fer = m.addMenu("&Ferramentas")
        itens = [("Minha lista de termos...", self._editar_termos),
                 ("Tipos de dados a procurar...", self._editar_tipos),
                 ("Adicionar ao menu \"Enviar para\" do Windows", self._enviar_para),
                 ("Verificar OCR", self._verificar_ocr),
                 ("Abrir pasta de configurações", lambda: abrir_no_sistema(pasta_config()))]
        if not sys.platform.startswith("win"):
            itens = [i for i in itens if "Enviar para" not in i[0]]
        for rotulo, acao in itens:
            a = QAction(rotulo, self)
            a.setMenuRole(QAction.MenuRole.NoRole)
            a.triggered.connect(acao)
            fer.addAction(a)
        aj = m.addMenu("Aj&uda")
        a = QAction("Sobre", self)
        a.setMenuRole(QAction.MenuRole.AboutRole)
        a.triggered.connect(self._sobre)
        aj.addAction(a)

    def _ajustar_a_tela(self) -> None:
        """Tamanho inicial que cabe na área livre da tela (sem a barra de tarefas).

        Com 820x720 fixos, num notebook 1366x768 a janela passava por baixo da barra de
        tarefas, porque sobram cerca de 720 px e ainda há a barra de título."""
        tela = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        margem_titulo = 40  # barra de título e bordas, que não entram no resize()
        largura = min(820, tela.width() - 20)
        altura = min(720, tela.height() - margem_titulo)
        self.resize(largura, altura)
        self.move(tela.x() + (tela.width() - largura) // 2,
                  tela.y() + max(0, (tela.height() - altura - margem_titulo) // 2))

    def _montar_tela(self) -> None:
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setSpacing(6)

        self.zona = ZonaSoltar(self._escolher_arquivos)
        lay.addWidget(self.zona)

        self.lista = _ListaCompacta()
        self.lista.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.lista.setMinimumHeight(80)
        lay.addWidget(QLabel("Itens a processar:"))
        lay.addWidget(self.lista, 1)
        bl = QHBoxLayout()
        for rotulo, acao in [("Adicionar arquivos", self._escolher_arquivos),
                             ("Adicionar pasta", self._escolher_pasta),
                             ("Remover selecionados", self._remover),
                             ("Limpar lista", self.lista.clear)]:
            b = QPushButton(rotulo)
            b.clicked.connect(acao)
            bl.addWidget(b)
        bl.addStretch()
        lay.addLayout(bl)

        # duas colunas de opções: em telas baixas (ex.: notebook 1366x768) a lista de uma
        # coluna só não cabia e o Qt espremia os itens
        opcoes = QGroupBox("Opções")
        lo = QVBoxLayout(opcoes)
        lo.setSpacing(4)
        grade = QGridLayout()
        grade.setHorizontalSpacing(24)
        grade.setVerticalSpacing(4)
        self.cb_revisar = QCheckBox("Revisar antes de salvar (recomendado)")
        self.cb_ocr = QCheckBox("Usar OCR em PDFs digitalizados e imagens")
        self.cb_forcar = QCheckBox("OCR também em páginas que já têm texto (mais lento)")
        self.cb_remover_img = QCheckBox("Remover as imagens do Word e do Excel")
        self.cb_remover_img.setToolTip(
            "O OCR lê texto em imagens, mas erra em fotos tortas ou borradas e não enxerga rosto,\n"
            "assinatura, carimbo ou digital. Marcando esta opção, cada imagem sai da cópia e, no Word,\n"
            "fica no lugar o texto \"[imagem removida]\".")
        self.cb_global = QCheckBox("Mesmo código para a mesma pessoa no lote todo")
        self.cb_global.setToolTip("Com a opção marcada, a mesma pessoa recebe o mesmo código (ex.: PESSOA_1)\n"
                                  "em todos os arquivos processados juntos.")
        self.cb_relatorio = QCheckBox("Gerar relatório de-para (tem os dados originais)")
        self.cb_relatorio.setToolTip(
            "Planilha que liga cada código (ex.: PESSOA_1) ao dado original e permite desfazer a\n"
            "anonimização. É gravada na pasta \"Relatório de-para (NÃO COMPARTILHAR)\", ao lado dos\n"
            "originais, e nunca dentro da pasta com os documentos anonimizados.")
        self.cb_sub = QCheckBox("Incluir subpastas")
        self.cb_revisar.setToolTip("Mostra tudo o que foi encontrado para você conferir, desmarcar ou "
                                   "acrescentar\nantes de gravar as cópias.")
        self.cb_forcar.setToolTip("Lê com OCR também as imagens dentro de páginas de PDF que já têm texto.")
        colunas = [(self.cb_revisar, self.cb_ocr, self.cb_forcar, self.cb_remover_img),
                   (self.cb_global, self.cb_relatorio, self.cb_sub)]
        for c, caixas in enumerate(colunas):
            for linha, cb in enumerate(caixas):
                grade.addWidget(cb, linha, c)
        grade.setColumnStretch(2, 1)
        lo.addLayout(grade)
        self.cb_ocr.toggled.connect(self.cb_forcar.setEnabled)

        destino = QHBoxLayout()
        self.rb_lado = QRadioButton("Salvar na subpasta \"anonimizados\", ao lado do original")
        self.rb_pasta = QRadioButton("Salvar em:")
        grupo = QButtonGroup(self)
        grupo.addButton(self.rb_lado)
        grupo.addButton(self.rb_pasta)
        self.ed_pasta = QLineEdit()
        b_pasta = QPushButton("...")
        b_pasta.setFixedWidth(32)
        b_pasta.clicked.connect(self._escolher_destino)
        lo.addWidget(self.rb_lado)
        destino.addWidget(self.rb_pasta)
        destino.addWidget(self.ed_pasta, 1)
        destino.addWidget(b_pasta)
        lo.addLayout(destino)
        lay.addWidget(opcoes)

        self.botao = QPushButton("Anonimizar")
        self.botao.setMinimumHeight(40)
        self.botao.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.botao.clicked.connect(self.iniciar)
        self.progresso = QProgressBar()
        self.progresso.setTextVisible(True)
        self.log = _RegistroCompacto()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(60)
        self.log.setMaximumHeight(140)
        self.log.setAcceptDrops(False)
        lay.addWidget(self.botao)
        lay.addWidget(self.progresso)
        lay.addWidget(self.log)
        # em telas muito baixas, rola em vez de espremer os controles
        rolagem = QScrollArea()
        rolagem.setWidgetResizable(True)
        rolagem.setFrameShape(QFrame.Shape.NoFrame)
        rolagem.setWidget(central)
        self.setCentralWidget(rolagem)
        self._carregar_opcoes()

    def _carregar_opcoes(self) -> None:
        c = self.cfg
        self.cb_revisar.setChecked(c.revisar)
        self.cb_ocr.setChecked(c.ocr)
        self.cb_forcar.setChecked(c.forcar_ocr)
        self.cb_forcar.setEnabled(c.ocr)
        self.cb_remover_img.setChecked(c.remover_imagens)
        self.cb_global.setChecked(c.codigos_globais)
        self.cb_relatorio.setChecked(c.gerar_relatorio)
        self.cb_sub.setChecked(c.incluir_subpastas)
        self.ed_pasta.setText(c.pasta_saida)
        (self.rb_pasta if c.pasta_saida else self.rb_lado).setChecked(True)

    def _ler_opcoes(self) -> None:
        c = self.cfg
        c.revisar = self.cb_revisar.isChecked()
        c.ocr = self.cb_ocr.isChecked()
        c.forcar_ocr = self.cb_forcar.isChecked()
        c.remover_imagens = self.cb_remover_img.isChecked()
        c.codigos_globais = self.cb_global.isChecked()
        c.gerar_relatorio = self.cb_relatorio.isChecked()
        c.incluir_subpastas = self.cb_sub.isChecked()
        c.pasta_saida = self.ed_pasta.text().strip() if self.rb_pasta.isChecked() else ""
        salvar_config(c)

    # ------------------------------------------------------- arrastar e soltar
    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()
            self.zona.destacar(True)

    def dragLeaveEvent(self, ev):
        self.zona.destacar(False)

    def dropEvent(self, ev):
        self.zona.destacar(False)
        caminhos = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
        self.adicionar(caminhos)
        ev.acceptProposedAction()

    def adicionar(self, caminhos: list[str]) -> None:
        existentes = {self.lista.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.lista.count())}
        estilo = self.style()
        for c in caminhos:
            p = Path(c)
            if not p.exists() or str(p) in existentes:
                continue
            icone = estilo.standardIcon(QStyle.StandardPixmap.SP_DirIcon if p.is_dir()
                                        else QStyle.StandardPixmap.SP_FileIcon)
            item = QListWidgetItem(icone, str(p))
            item.setData(Qt.ItemDataRole.UserRole, str(p))
            self.lista.addItem(item)

    def _entradas(self) -> list[str]:
        return [self.lista.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.lista.count())]

    def _escolher_arquivos(self) -> None:
        filtro = "Documentos (" + " ".join(f"*{e}" for e in EXTENSOES) + ");;Todos (*.*)"
        arquivos, _ = QFileDialog.getOpenFileNames(self, "Escolher arquivos", "", filtro)
        self.adicionar(arquivos)

    def _escolher_pasta(self) -> None:
        pasta = QFileDialog.getExistingDirectory(self, "Escolher pasta")
        if pasta:
            self.adicionar([pasta])

    def _escolher_destino(self) -> None:
        pasta = QFileDialog.getExistingDirectory(self, "Pasta de saída")
        if pasta:
            self.ed_pasta.setText(pasta)
            self.rb_pasta.setChecked(True)

    def _remover(self) -> None:
        for item in self.lista.selectedItems():
            self.lista.takeItem(self.lista.row(item))

    # ----------------------------------------------------------------- fluxo
    def _escrever(self, msg: str) -> None:
        self.log.appendPlainText(msg)

    def _ocupado(self, sim: bool) -> None:
        self.botao.setEnabled(not sim)
        self.lista.setEnabled(not sim)
        self.setAcceptDrops(not sim)

    def _progresso(self, i: int, total: int, msg: str) -> None:
        self.progresso.setMaximum(max(total, 1))
        self.progresso.setValue(i)
        self.progresso.setFormat(f"{msg}  (%v/%m)")

    def _rodar(self, funcao, ao_terminar) -> None:
        self.trabalho = Trabalho(funcao, self)
        self.trabalho.progresso.connect(self._progresso)
        self.trabalho.concluido.connect(ao_terminar)
        self.trabalho.falhou.connect(self._falhou)
        self._ocupado(True)
        self.trabalho.start()

    def _falhou(self, detalhe: str) -> None:
        self._ocupado(False)
        self._escrever(detalhe)
        QMessageBox.critical(self, "Erro", "Ocorreu um erro inesperado. Detalhes no registro abaixo.")

    def iniciar(self) -> None:
        entradas = self._entradas()
        if not entradas:
            QMessageBox.information(self, NOME_APP, "Arraste arquivos ou pastas para a janela primeiro.")
            return
        self._ler_opcoes()
        self.termos = carregar_termos()
        if self.cfg.ocr and not ocr_disponivel(self.cfg.idioma_ocr)[0]:
            self._escrever("Aviso: " + ocr_disponivel(self.cfg.idioma_ocr)[1])
        self.sessao = Sessao(self.cfg, self.termos)
        self.sessao.carregar(entradas)
        self.log.clear()
        for msg in self.sessao.ignorados:
            self._escrever(f"Ignorado: {msg}")
        if not self.sessao.arquivos:
            QMessageBox.information(self, NOME_APP, "Nenhum arquivo suportado foi encontrado.")
            return
        self._escrever(f"{len(self.sessao.arquivos)} arquivo(s) na fila.")
        self._rodar(self.sessao.analisar, self._analise_concluida)

    def _analise_concluida(self) -> None:
        self._ocupado(False)
        s = self.sessao
        self._avisos_vistos = {}
        for a in s.arquivos:
            if a.erro:
                self._escrever(f"Erro em {a.caminho.name}: {a.erro}")
            for av in a.avisos:  # já na análise, antes de decidir
                self._escrever(f"   Aviso ({a.caminho.name}): {av}")
            self._avisos_vistos[a.chave] = len(a.avisos)
        if not s.registro.entidades:
            # a cópia é gerada mesmo assim: ela ainda perde metadados, objetos incorporados,
            # macros e, se a opção estiver marcada, as imagens
            QMessageBox.information(
                self, NOME_APP,
                "Nenhum dado pessoal foi detectado. Se houver nomes não reconhecidos, cadastre-os em "
                "Ferramentas > Minha lista de termos.\n\nA cópia será gerada mesmo assim, sem metadados, "
                "objetos incorporados e macros" + (" e sem as imagens." if self.cfg.remover_imagens else "."))
        if self.cfg.revisar:
            dlg = DialogoRevisao(s, self)
            if not aceito(dlg.exec()):
                self._escrever("Cancelado na revisão. Nenhum arquivo foi gravado.")
                return
        self._rodar(s.aplicar, self._aplicacao_concluida)

    def _aplicacao_concluida(self) -> None:
        self._ocupado(False)
        s = self.sessao
        ok = [a for a in s.arquivos if a.saida]
        for a in s.arquivos:
            if a.saida:
                self._escrever(f"OK: {a.saida}")
            if a.erro:
                self._escrever(f"Erro em {a.caminho.name}: {a.erro}")
            for av in a.avisos[getattr(self, "_avisos_vistos", {}).get(a.chave, 0):]:
                self._escrever(f"   Aviso ({a.caminho.name}): {av}")
        relatorio = None
        if self.cfg.gerar_relatorio and ok:
            pasta = s.pasta_relatorio()
            if pasta:
                relatorio = gerar(s, pasta)
                self._escrever(f"Relatório com os dados originais (não compartilhe): {relatorio}")
        erros = sum(1 for a in s.arquivos if a.erro)
        avisos = sum(len(a.avisos) for a in s.arquivos)
        caixa = QMessageBox(self)
        caixa.setWindowTitle("Concluído")
        caixa.setText(f"{len(ok)} cópia(s) gerada(s)." + (f" {erros} com erro." if erros else "")
                      + (f"\n{avisos} aviso(s): veja o registro na janela." if avisos else ""))
        if ok:
            mensagem = "Confira as cópias antes de compartilhá-las."
            formatos_com_imagens = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
            if not self.cfg.remover_imagens:
                formatos_com_imagens.update({".docx", ".xlsx"})
            if any(a.saida.suffix.lower() in formatos_com_imagens for a in ok):
                mensagem += ("\n\nA verificação final não cobre todas as imagens. No PDF, a releitura "
                             "por OCR procura somente dados já identificados nas páginas analisadas por OCR. "
                             "Revise visualmente as imagens e as páginas digitalizadas das cópias.")
            caixa.setInformativeText(mensagem)
        abrir = caixa.addButton("Abrir pasta", QMessageBox.ButtonRole.AcceptRole) if ok else None
        caixa.addButton("Fechar", QMessageBox.ButtonRole.RejectRole)
        caixa.exec()
        if abrir is not None and caixa.clickedButton() is abrir:
            # abre a pasta com os documentos anonimizados, e não a do relatório
            abrir_no_sistema(Path(self.cfg.pasta_saida) if self.cfg.pasta_saida else ok[0].saida.parent)

    # --------------------------------------------------------------- menus
    def _editar_termos(self) -> None:
        dlg = DialogoTermos(carregar_termos(), self)
        if aceito(dlg.exec()):
            self.termos = dlg.resultado()
            salvar_termos(self.termos)

    def _editar_tipos(self) -> None:
        dlg = DialogoTipos(self.cfg.tipos, self)
        if aceito(dlg.exec()):
            self.cfg.tipos = dlg.resultado()
            salvar_config(self.cfg)

    def _verificar_ocr(self) -> None:
        ok, msg = ocr_disponivel(self.cfg.idioma_ocr)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "OCR", msg)

    def _enviar_para(self) -> None:
        if not sys.platform.startswith("win"):
            QMessageBox.information(self, "Enviar para", "Disponível apenas no Windows.")
            return
        if not getattr(sys, "frozen", False):
            QMessageBox.information(self, "Enviar para", "Disponível na versão executável (.exe).")
            return
        destino = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "SendTo" / f"{NOME_APP}.lnk"
        alvo = sys.executable
        ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{destino}');"
              f"$s.TargetPath='{alvo}';$s.WorkingDirectory='{Path(alvo).parent}';"
              f"$s.IconLocation='{alvo},0';$s.Save()")
        try:
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            QMessageBox.information(self, "Enviar para", "Pronto. Clique com o botão direito em arquivos ou "
                                    f"pastas > Enviar para > {NOME_APP}.")
        except Exception as e:
            QMessageBox.warning(self, "Enviar para", f"Não foi possível criar o atalho: {e}")

    def _sobre(self) -> None:
        QMessageBox.about(self, "Sobre", (
            f"<b>{NOME_APP} {__version__}</b><br>Autor: {AUTOR}<br><br>"
            "Anonimiza dados pessoais em documentos, 100% no seu computador: nenhum arquivo é "
            "enviado para a internet.<br><br>A detecção automática não é infalível. Revise sempre o "
            "resultado antes de compartilhar.<br><br>Licença GPL-3.0. "
            "<a href='https://github.com/n-lobato/anonimizador-lgpd'>github.com/n-lobato/anonimizador-lgpd</a>"))

    def closeEvent(self, ev):
        if self.trabalho and self.trabalho.isRunning():
            self.trabalho.cancelar()
            self.trabalho.wait(3000)
        try:
            self._ler_opcoes()
        except Exception:
            pass
        ev.accept()


class _ReceberArquivos(QObject):
    """No Mac, arquivos soltos sobre o ícone do Dock (ou abertos com "Abrir com")
    chegam como evento FileOpen, e não como argumentos da linha de comando."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.janela: JanelaPrincipal | None = None
        self.pendentes: list[str] = []

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.FileOpen:
            caminho = ev.file()
            if caminho:
                if self.janela is not None:
                    self.janela.adicionar([caminho])
                    self.janela.raise_()
                    self.janela.activateWindow()
                else:
                    self.pendentes.append(caminho)
            return True
        return False


def executar(argv: list[str]) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(NOME_APP)
    app.setStyle("Fusion")
    receptor = _ReceberArquivos(app)
    app.installEventFilter(receptor)
    # argumentos que o macOS acrescenta ao abrir o app (ex.: -psn_0_12345) começam com "-"
    janela = JanelaPrincipal([a for a in argv if not a.startswith("-")])
    receptor.janela = janela
    if receptor.pendentes:
        janela.adicionar(receptor.pendentes)
    janela.show()
    return app.exec()
