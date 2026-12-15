import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")


def test_janela_e_revisao_abrem(tmp_path, peticao):
    from PySide6.QtWidgets import QApplication

    from anonimizador.config import Configuracao, Termos
    from anonimizador.gui.dialogos import DialogoTermos, DialogoTipos
    from anonimizador.gui.janela import JanelaPrincipal
    from anonimizador.gui.revisao import DialogoRevisao
    from anonimizador.processador import Sessao

    app = QApplication.instance() or QApplication([])
    f = tmp_path / "p.txt"
    f.write_text(peticao, encoding="utf-8")
    j = JanelaPrincipal([str(f)])
    assert j.lista.count() == 1
    s = Sessao(Configuracao(), Termos())
    s.carregar([f])
    s.analisar()
    d = DialogoRevisao(s)
    assert d.tabela.rowCount() == len(s.registro.entidades)
    d._marcar(False)
    assert not any(e.ativo for e in s.registro.entidades.values())
    d.tabela.selectRow(0)
    d._mostrar_contexto()
    assert d.contexto.toPlainText()
    dt = DialogoTermos(Termos([{"termo": "Zeca", "tipo": "PESSOA"}], ["Tribunal"]))
    dt.resultado()
    dtp = DialogoTipos(["CPF"])
    dtp.resultado()
    # destrói os widgets agora, e não na saída do Python (evita falha ao encerrar)
    for w in (d, dt, dtp, j):
        w.close()
        w.deleteLater()
    app.processEvents()


@pytest.mark.parametrize(("extensao", "remover_imagens", "mostra_aviso"), [
    (".PDF", True, True),
    (".png", False, True),
    (".docx", False, True),
    (".docx", True, False),
    (".txt", False, False),
    (None, False, False),
])
def test_conclusao_avisa_quando_a_copia_pode_conter_imagens(
        tmp_path, monkeypatch, extensao, remover_imagens, mostra_aviso):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication, QMessageBox

    from anonimizador.gui.janela import JanelaPrincipal
    from anonimizador.processador import Arquivo

    app = QApplication.instance() or QApplication([])
    j = JanelaPrincipal()
    j.cfg.gerar_relatorio = False
    j.cfg.remover_imagens = remover_imagens
    arquivo = Arquivo(tmp_path / ("original" + (extensao or ".pdf")))
    if extensao:
        arquivo.saida = tmp_path / ("copia" + extensao)
    else:
        arquivo.erro = "Não foi possível salvar."
    j.sessao = SimpleNamespace(arquivos=[arquivo])
    mensagens = []

    def capturar(caixa):
        mensagens.append((caixa.text(), caixa.informativeText()))

    monkeypatch.setattr(QMessageBox, "exec", capturar)
    j._aplicacao_concluida()

    assert len(mensagens) == 1
    titulo, informacao = mensagens[0]
    assert "cópia(s) gerada(s)" in titulo
    assert ("A verificação final não cobre todas as imagens" in informacao) is mostra_aviso
    assert bool(informacao) is bool(extensao)
    j.close()
    j.deleteLater()
    app.processEvents()
