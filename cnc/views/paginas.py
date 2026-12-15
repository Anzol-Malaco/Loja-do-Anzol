import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from ..extensions import limiter
from ..services import email

bp = Blueprint("paginas", __name__)

PAGINAS = {
    "sobre": "Sobre a CNC Imports",
    "como-comprar": "Como comprar",
    "envio": "Fretes e envio",
    "pagamento": "Formas de pagamento",
    "trocas": "Trocas e devoluções",
    "garantia": "Garantia",
    "privacidade": "Política de privacidade",
}


@bp.route("/info/<pagina>")
def info(pagina):
    if pagina not in PAGINAS:
        abort(404)
    return render_template(f"paginas/{pagina}.html", titulo=PAGINAS[pagina], paginas=PAGINAS, atual=pagina)


@bp.route("/contato", methods=["GET", "POST"])
@limiter.limit("3 per minute", methods=["POST"])
def contato():
    if request.method == "POST":
        nome = (request.form.get("nome") or "").strip()[:120]
        mail = (request.form.get("email") or "").strip()[:160]
        telefone = (request.form.get("telefone") or "").strip()[:30]
        mensagem = (request.form.get("mensagem") or "").strip()[:4000]
        if request.form.get("site"):  # campo-isca contra robôs
            return redirect(url_for("paginas.contato"))
        if not nome or not mensagem or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", mail):
            flash("Preencha nome, e-mail e mensagem.", "erro")
        else:
            email.avisar_loja(f"Contato pelo site — {nome}", "contato", responder_para=mail, nome=nome, email=mail,
                              telefone=telefone, mensagem=mensagem)
            flash("Mensagem enviada. Respondemos em breve.", "ok")
            return redirect(url_for("paginas.contato"))
    return render_template("paginas/contato.html", titulo="Fale conosco", paginas=PAGINAS, atual="contato")
