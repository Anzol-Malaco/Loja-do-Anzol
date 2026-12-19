"""Prepara o banco ao iniciar, para hospedagens sem Shell (ex.: plano grátis do Render).

- Banco sem produtos: cria as categorias e importa o produtos.xlsx do repositório.
- Uma única vez: produtos sem foto recebem a foto de fotos_iniciais/mapa.json (nome do produto ->
  arquivo), enviada ao bucket (ou ao disco local). Fotos já cadastradas nunca são trocadas.
- ADMIN_EMAIL e ADMIN_SENHA definidos: cria esse administrador se ele ainda não existir
  (a senha de quem já existe nunca é trocada).

Vários processos do gunicorn iniciam juntos: uma trava (advisory lock no PostgreSQL, arquivo de
trava no SQLite) garante que só um deles cria as tabelas e prepara o banco por vez; os outros
encontram o trabalho já feito.
"""
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from flask import current_app
from sqlalchemy import text

from ..config import BASE_DIR
from ..extensions import db
from ..models import Configuracao, Produto, Usuario
from . import fotos, planilha

log = logging.getLogger(__name__)
TRAVA = 0x434E43  # "CNC"


def preparar(app, completo=True):
    """Cria as tabelas e, se completo, importa o catálogo e cria o administrador."""
    with app.app_context(), _trava(app):
        db.create_all()
        if not completo:
            return
        try:
            _catalogo()
            _admin()
            _fotos_iniciais()
        except Exception:
            db.session.rollback()
            log.exception("Falha ao preparar o banco; a loja segue funcionando.")
        finally:
            db.session.remove()


@contextmanager
def _trava(app):
    if db.engine.dialect.name == "postgresql":
        with db.engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": TRAVA})
            try:
                yield
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": TRAVA})
                conn.commit()
        return
    banco = db.engine.url.database
    if not banco or banco == ":memory:":
        yield
        return
    arquivo = Path(banco + ".trava")
    limite = time.monotonic() + 120
    while True:
        try:
            fd = os.open(arquivo, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                velha = time.time() - arquivo.stat().st_mtime > 120
            except FileNotFoundError:
                continue  # acabou de ser liberada
            if velha or time.monotonic() > limite:
                arquivo.unlink(missing_ok=True)  # trava esquecida por um processo que morreu
            time.sleep(0.2)
    try:
        yield
    finally:
        os.close(fd)
        arquivo.unlink(missing_ok=True)


def _catalogo():
    planilha.garantir_categorias()
    if Produto.query.first() is not None:
        return
    arquivo = BASE_DIR / "produtos.xlsx"
    if not arquivo.exists():
        log.warning("Catálogo vazio e produtos.xlsx não encontrado.")
        return
    r = planilha.importar(arquivo)
    log.info("Catálogo importado de produtos.xlsx: %s criados, %s erros.", r["criados"], len(r["erros"]))


def _admin():
    email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
    senha = os.environ.get("ADMIN_SENHA") or ""
    if not email:
        return
    u = Usuario.query.filter_by(email=email).first()
    if u is None:
        if len(senha) < 8:
            log.warning("ADMIN_SENHA ausente ou com menos de 8 caracteres: administrador não criado.")
            return
        u = Usuario(email=email, nome="Administrador")
        u.set_senha(senha)
        db.session.add(u)
        log.info("Administrador %s criado.", email)
    if not u.is_admin:
        u.is_admin = True
    db.session.commit()


FOTOS_INICIAIS = BASE_DIR / "fotos_iniciais"
FLAG_FOTOS = "fotos_iniciais_aplicadas"


def _fotos_iniciais():
    _reparar_fotos_iniciais()
    if db.session.get(Configuracao, FLAG_FOTOS) is not None:
        return
    mapa_arquivo = FOTOS_INICIAIS / "mapa.json"
    if not mapa_arquivo.exists():
        return
    mapa = json.loads(mapa_arquivo.read_text(encoding="utf-8"))
    pendentes = [(p, mapa[p.nome]) for p in Produto.query.filter(Produto.imagem.is_(None) | (Produto.imagem == ""))
                 if mapa.get(p.nome) and (FOTOS_INICIAIS / mapa[p.nome]).is_file()]
    enviadas = _enviar({a for _, a in pendentes})
    for p, arquivo in pendentes:
        p.imagem = enviadas[arquivo]
    ligados = len(pendentes)
    db.session.add(Configuracao(chave=FLAG_FOTOS, valor=str(ligados)))
    db.session.commit()
    log.info("Fotos iniciais: %s produtos receberam foto (%s arquivos enviados).", ligados, len(enviadas))


def _reparar_fotos_iniciais():
    """Fotos iniciais gravadas no disco local (sem bucket) somem a cada deploy em hospedagem sem disco
    permanente. A cada início: com bucket ativo, passa essas fotos para o bucket; sem bucket, regrava as
    que sumiram. Assim elas nunca ficam quebradas."""
    locais = Produto.query.filter(Produto.imagem.like("inicial-%")).all()
    if not locais:
        return 0
    pasta = Path(current_app.config["UPLOAD_DIR"])
    bucket = fotos.usa_bucket()
    arquivos = {p.imagem.removeprefix("inicial-") for p in locais}
    arquivos = {a for a in arquivos if (FOTOS_INICIAIS / a).is_file()}
    if bucket:
        novos = _enviar(arquivos)
        for p in locais:
            p.imagem = novos.get(p.imagem.removeprefix("inicial-"), p.imagem)
    else:
        novos = {}
        for a in arquivos:
            if not (pasta / ("inicial-" + a)).exists():
                (pasta / ("inicial-" + a)).write_bytes((FOTOS_INICIAIS / a).read_bytes())
    db.session.commit()
    log.warning("Fotos iniciais no disco: %s produtos; bucket %s; %s arquivos enviados ao bucket.",
                len(locais), "ativo" if bucket else "desligado", len(novos))
    return len(novos)


def _enviar(arquivos):
    """Grava os arquivos de fotos_iniciais (bucket ou disco) e devolve {arquivo: valor de Produto.imagem}.
    Em paralelo: a inicialização do processo não pode demorar (o gunicorn derruba após 30 s)."""
    app = current_app._get_current_object()

    def um(arquivo):
        with app.app_context():
            # nome fixo: se o envio for repetido, sobrescreve em vez de criar cópias
            return arquivo, fotos.salvar_bytes((FOTOS_INICIAIS / arquivo).read_bytes(), "inicial-" + arquivo,
                                               "image/webp")

    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(um, sorted(arquivos)))
