import logging
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, g, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import BASE_DIR, DevConfig, Config
from .extensions import csrf, db, limiter, login_manager


def create_app(config_class=None):
    load_dotenv()
    if config_class is None:
        config_class = DevConfig if os.environ.get("FLASK_ENV") == "development" else Config

    app = Flask(__name__, instance_path=str(BASE_DIR / "instance"))
    app.config.from_object(config_class)
    if not app.config.get("SECRET_KEY"):
        raise RuntimeError("Defina a variável de ambiente SECRET_KEY.")
    app.config.setdefault("UPLOAD_DIR", os.environ.get("UPLOAD_DIR") or str(BASE_DIR / "instance" / "uploads"))
    Path(app.instance_path).mkdir(exist_ok=True)
    Path(app.config["UPLOAD_DIR"]).mkdir(parents=True, exist_ok=True)

    # Render fica atrás de um proxy: respeita X-Forwarded-For/Proto (IP real e HTTPS)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    logging.basicConfig(level=logging.INFO)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    limiter.init_app(app)

    from . import models  # noqa: F401

    @login_manager.user_loader
    def carregar_usuario(uid):
        return db.session.get(models.Usuario, int(uid))

    from .views import admin, conta, loja, paginas, webhooks
    app.register_blueprint(loja.bp)
    app.register_blueprint(conta.bp)
    app.register_blueprint(paginas.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(webhooks.bp)
    csrf.exempt(webhooks.bp)

    _filtros(app)
    _contexto(app)
    _seguranca(app)

    from .cli import registrar
    registrar(app)

    from .services import preparo
    preparo.preparar(app, completo=app.config.get("AUTO_PREPARAR", False))
    return app


def formatar_brl(centavos):
    if centavos is None:
        return "—"
    reais = f"{abs(int(centavos)) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{'-' if centavos < 0 else ''}R$ {reais}"


def _filtros(app):
    from .models import _num
    app.jinja_env.filters["brl"] = formatar_brl
    app.jinja_env.filters["mm"] = lambda v: "" if v is None else _num(v)
    app.jinja_env.filters["data"] = lambda d: d.strftime("%d/%m/%Y %H:%M") if d else ""
    app.jinja_env.filters["cep"] = lambda c: f"{c[:5]}-{c[5:]}" if c and len(c) == 8 else (c or "")


def _contexto(app):
    from .models import DESENHOS, MATERIAIS, OPERACOES, STATUS_PEDIDO, Categoria, Produto
    from .services import carrinho, config_loja

    @app.context_processor
    def globais():
        if "cfg" not in g:
            g.cfg = config_loja.todas()
        fone = re.sub(r"\D", "", g.cfg.get("whatsapp", ""))

        def whatsapp(texto=""):
            if not fone:
                return None
            from urllib.parse import quote
            return f"https://wa.me/{fone}" + (f"?text={quote(texto)}" if texto else "")

        def categorias_menu():
            ids = db.session.query(Produto.categoria_id).filter(Produto.ativo.is_(True)).distinct()
            return Categoria.query.filter(Categoria.id.in_(ids)).order_by(Categoria.ordem, Categoria.nome).all()

        return {
            "cfg": g.cfg,
            "whatsapp": whatsapp,
            "carrinho_qtd": carrinho.contar(),
            "categorias_menu": categorias_menu,
            "MATERIAIS": MATERIAIS,
            "OPERACOES": OPERACOES,
            "DESENHOS": DESENHOS,
            "STATUS_PEDIDO": STATUS_PEDIDO,
        }


def _seguranca(app):
    @app.after_request
    def cabecalhos(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.is_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    @app.errorhandler(404)
    def nao_encontrado(e):
        return render_template("erro.html", codigo=404, mensagem="Página não encontrada."), 404

    @app.errorhandler(429)
    def muitas(e):
        return render_template("erro.html", codigo=429, mensagem="Muitas tentativas. Aguarde um minuto e tente de novo."), 429

    @app.errorhandler(500)
    def interno(e):
        db.session.rollback()
        return render_template("erro.html", codigo=500, mensagem="Algo deu errado do nosso lado. Tente novamente."), 500
