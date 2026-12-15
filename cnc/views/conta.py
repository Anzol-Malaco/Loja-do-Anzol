import re
from urllib.parse import urlparse

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from ..extensions import db, limiter
from ..models import Pedido, Usuario
from ..services import carrinho, email

bp = Blueprint("conta", __name__, url_prefix="/conta")

CAMPOS_PERFIL = ("nome", "telefone", "tipo", "documento", "empresa", "cep", "endereco", "numero",
                 "complemento", "bairro", "cidade", "uf")


def _destino_seguro(url):
    if url and urlparse(url).netloc == "" and url.startswith("/") and not url.startswith("//"):
        return url
    return url_for("conta.painel")


def _limpar_perfil(form):
    d = {c: (form.get(c) or "").strip() for c in CAMPOS_PERFIL}
    d["telefone"] = re.sub(r"\D", "", d["telefone"])
    d["documento"] = re.sub(r"\D", "", d["documento"])
    d["cep"] = re.sub(r"\D", "", d["cep"])[:8]
    d["uf"] = d["uf"].upper()[:2]
    d["tipo"] = "pj" if d["tipo"] == "pj" else "pf"
    return d


@bp.route("/entrar", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def entrar():
    if current_user.is_authenticated:
        return redirect(url_for("conta.painel"))
    if request.method == "POST":
        u = Usuario.query.filter_by(email=(request.form.get("email") or "").strip().lower()).first()
        if u and u.verificar_senha(request.form.get("senha") or ""):
            login_user(u, remember=bool(request.form.get("lembrar")))
            return redirect(_destino_seguro(request.args.get("next")))
        flash("E-mail ou senha incorretos.", "erro")
    return render_template("conta/entrar.html")


@bp.route("/cadastrar", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def cadastrar():
    if current_user.is_authenticated:
        return redirect(url_for("conta.painel"))
    form = _limpar_perfil(request.form) if request.method == "POST" else {}
    if request.method == "POST":
        mail = (request.form.get("email") or "").strip().lower()
        senha = request.form.get("senha") or ""
        erros = []
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", mail):
            erros.append("Informe um e-mail válido.")
        elif Usuario.query.filter_by(email=mail).first():
            erros.append("Já existe uma conta com esse e-mail. Entre ou recupere a senha.")
        if len(senha) < 8:
            erros.append("A senha precisa de pelo menos 8 caracteres.")
        if len(form["nome"]) < 3:
            erros.append("Informe seu nome.")
        if form["tipo"] == "pj" and len(form["documento"]) != 14:
            erros.append("Para empresa, informe um CNPJ com 14 dígitos.")
        if erros:
            for e in erros:
                flash(e, "erro")
        else:
            u = Usuario(email=mail, **form)
            u.set_senha(senha)
            db.session.add(u)
            db.session.commit()
            login_user(u)
            flash("Conta criada. Bem-vindo à CNC Imports!", "ok")
            return redirect(_destino_seguro(request.args.get("next")))
        form["email"] = mail
    return render_template("conta/cadastrar.html", form=form)


@bp.route("/sair")
def sair():
    logout_user()
    return redirect(url_for("loja.home"))


@bp.route("/")
@login_required
def painel():
    lista = current_user.pedidos.limit(50).all()
    return render_template("conta/painel.html", pedidos=lista)


@bp.route("/dados", methods=["GET", "POST"])
@login_required
def dados():
    if request.method == "POST":
        form = _limpar_perfil(request.form)
        if len(form["nome"]) < 3:
            flash("Informe seu nome.", "erro")
        else:
            for k, v in form.items():
                setattr(current_user, k, v)
            nova = request.form.get("nova_senha") or ""
            if nova:
                if not current_user.verificar_senha(request.form.get("senha_atual") or ""):
                    flash("Senha atual incorreta; a senha não foi alterada.", "erro")
                    db.session.commit()
                    return redirect(url_for("conta.dados"))
                if len(nova) < 8:
                    flash("A nova senha precisa de pelo menos 8 caracteres.", "erro")
                    db.session.commit()
                    return redirect(url_for("conta.dados"))
                current_user.set_senha(nova)
            db.session.commit()
            flash("Dados atualizados.", "ok")
            return redirect(url_for("conta.dados"))
    return render_template("conta/dados.html", form=current_user)


@bp.post("/pedidos/<codigo>/repetir")
@login_required
def repetir(codigo):
    pedido = Pedido.query.filter_by(codigo=codigo, usuario_id=current_user.id).first_or_404()
    adicionados = 0
    for item in pedido.itens:
        if item.produto and item.produto.disponivel:
            carrinho.adicionar(item.produto.id, item.quantidade)
            adicionados += 1
    faltaram = len(pedido.itens) - adicionados
    flash(f"{adicionados} item(ns) adicionados ao carrinho com os preços de hoje."
          + (f" {faltaram} não estão mais disponíveis." if faltaram else ""), "ok")
    return redirect(url_for("loja.ver_carrinho"))


# ------------------------------------------------------------------ recuperação de senha

def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="redefinir-senha")


@bp.route("/esqueci", methods=["GET", "POST"])
@limiter.limit("3 per minute", methods=["POST"])
def esqueci():
    if request.method == "POST":
        u = Usuario.query.filter_by(email=(request.form.get("email") or "").strip().lower()).first()
        if u:
            # O hash atual entra no token: depois que a senha muda, o link deixa de valer
            token = _serializer().dumps({"id": u.id, "h": u.senha_hash[-12:]})
            link = url_for("conta.redefinir", token=token, _external=True)
            email.enviar(u.email, "Redefinir sua senha — CNC Imports", "redefinir_senha", usuario=u, link=link)
        flash("Se o e-mail estiver cadastrado, você vai receber um link para criar uma nova senha.", "ok")
        return redirect(url_for("conta.entrar"))
    return render_template("conta/esqueci.html")


@bp.route("/redefinir/<token>", methods=["GET", "POST"])
def redefinir(token):
    try:
        dados = _serializer().loads(token, max_age=3600)
    except (BadSignature, SignatureExpired):
        flash("Link inválido ou expirado. Peça um novo.", "erro")
        return redirect(url_for("conta.esqueci"))
    u = db.session.get(Usuario, dados.get("id"))
    if u is None or u.senha_hash[-12:] != dados.get("h"):
        flash("Link já utilizado. Peça um novo.", "erro")
        return redirect(url_for("conta.esqueci"))
    if request.method == "POST":
        senha = request.form.get("senha") or ""
        if len(senha) < 8:
            flash("A senha precisa de pelo menos 8 caracteres.", "erro")
        else:
            u.set_senha(senha)
            db.session.commit()
            login_user(u)
            flash("Senha alterada.", "ok")
            return redirect(url_for("conta.painel"))
    return render_template("conta/redefinir.html")
