import hmac
import re

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)
from flask_login import current_user
from sqlalchemy import or_

from ..extensions import db, limiter
from ..models import MATERIAIS, OPERACOES, Categoria, Pedido, Produto
from ..services import carrinho, config_loja, frete, pagamento, pedidos

bp = Blueprint("loja", __name__)

POR_PAGINA = 24
ORDENS = {
    "relevancia": (Produto.destaque.desc(), Produto.nome),
    "menor-preco": (Produto.preco_centavos,),
    "maior-preco": (Produto.preco_centavos.desc(),),
    "diametro": (Produto.diametro_mm, Produto.corte_mm),
    "nome": (Produto.nome,),
}


@bp.route("/")
def home():
    destaques = (Produto.query.filter_by(ativo=True, destaque=True)
                 .order_by(Produto.atualizado_em.desc()).limit(8).all())
    if len(destaques) < 4:
        destaques += (Produto.query.filter(Produto.ativo.is_(True), Produto.id.notin_([p.id for p in destaques]))
                      .order_by(Produto.criado_em.desc()).limit(8 - len(destaques)).all())
    hastes = _hastes_disponiveis()
    return render_template("loja/home.html", destaques=destaques, hastes=hastes)


def _hastes_disponiveis():
    linhas = (db.session.query(Produto.haste_mm).filter(Produto.ativo.is_(True), Produto.haste_mm.isnot(None))
              .distinct().order_by(Produto.haste_mm).all())
    return [h for (h,) in linhas]


def _floats(valores):
    out = []
    for v in valores:
        try:
            out.append(float(v.replace(",", ".")))
        except ValueError:
            pass
    return out


@bp.route("/catalogo")
@bp.route("/catalogo/<cat>")
def catalogo(cat=None):
    categoria = Categoria.query.filter_by(slug=cat).first_or_404() if cat else None
    q = request.args.get("q", "").strip()[:80]
    materiais = [m for m in request.args.getlist("material") if m in MATERIAIS]
    operacoes = [o for o in request.args.getlist("operacao") if o in OPERACOES]
    hastes = _floats(request.args.getlist("haste"))
    ordem = request.args.get("ordem", "relevancia")
    if ordem not in ORDENS:
        ordem = "relevancia"

    consulta = Produto.query.filter(Produto.ativo.is_(True))
    if categoria:
        consulta = consulta.filter(Produto.categoria_id == categoria.id)
    for termo in q.split():
        t = termo.replace("%", "").replace("_", "")
        mm = re.fullmatch(r"(\d+(?:[.,]\d+)?)mm", t.lower())
        if mm:
            t = mm.group(1)
        consulta = consulta.filter(or_(Produto.nome.ilike(f"%{t}%"), Produto.sku.ilike(f"%{t}%"),
                                       Produto.geometria.ilike(f"%{t}%")))
    if materiais:
        consulta = consulta.filter(or_(*[Produto.materiais.like(f"%{m}%") for m in materiais]))
    if operacoes:
        consulta = consulta.filter(or_(*[Produto.operacoes.like(f"%{o}%") for o in operacoes]))
    if hastes:
        consulta = consulta.filter(Produto.haste_mm.in_(hastes))

    pagina = consulta.order_by(*ORDENS[ordem]).paginate(
        page=request.args.get("pagina", 1, type=int), per_page=POR_PAGINA, error_out=False)

    def url_pagina(n):
        args = request.args.to_dict(flat=False)
        args["pagina"] = [n]
        return url_for("loja.catalogo", cat=cat, **args)

    return render_template(
        "loja/catalogo.html", categoria=categoria, pagina=pagina, q=q, materiais_sel=materiais,
        operacoes_sel=operacoes, hastes_sel=hastes, hastes=_hastes_disponiveis(), ordem=ordem,
        url_pagina=url_pagina, filtros_ativos=bool(materiais or operacoes or hastes),
    )


@bp.route("/p/<slug>")
def produto(slug):
    p = Produto.query.filter_by(slug=slug).first_or_404()
    if not p.ativo and not (current_user.is_authenticated and current_user.is_admin):
        abort(404)
    relacionados = (Produto.query.filter(Produto.ativo.is_(True), Produto.id != p.id,
                                         Produto.categoria_id == p.categoria_id)
                    .order_by(db.func.abs(db.func.coalesce(Produto.diametro_mm, 0) - (p.diametro_mm or 0)))
                    .limit(4).all())
    return render_template("loja/produto.html", p=p, relacionados=relacionados)


@bp.route("/media/<path:nome>")
def media(nome):
    return send_from_directory(current_app.config["UPLOAD_DIR"], nome, max_age=60 * 60 * 24 * 30)


# ------------------------------------------------------------------ carrinho

def _quer_json():
    return request.accept_mimetypes.best == "application/json" or request.is_json


@bp.route("/carrinho")
def ver_carrinho():
    return render_template("loja/carrinho.html", r=carrinho.resumo())


@bp.post("/carrinho/adicionar")
def carrinho_adicionar():
    p = db.session.get(Produto, request.form.get("produto_id", type=int) or 0)
    if p is None or not p.disponivel:
        if _quer_json():
            return jsonify(ok=False, erro="Produto indisponível."), 400
        flash("Produto indisponível.", "erro")
        return redirect(url_for("loja.catalogo"))
    carrinho.adicionar(p.id, max(1, request.form.get("quantidade", 1, type=int)))
    if _quer_json():
        return jsonify(ok=True, quantidade=carrinho.contar())
    flash(f"{p.nome} foi para o carrinho.", "ok")
    return redirect(request.form.get("voltar") or url_for("loja.ver_carrinho"))


@bp.post("/carrinho/atualizar")
def carrinho_atualizar():
    for chave, valor in request.form.items():
        if chave.startswith("qtd_"):
            try:
                carrinho.definir(int(chave[4:]), int(valor or 0))
            except ValueError:
                pass
    remover = request.form.get("remover", type=int)
    if remover:
        carrinho.definir(remover, 0)
    return redirect(url_for("loja.ver_carrinho"))


@bp.post("/api/frete")
@limiter.limit("20 per minute")
def api_frete():
    dados = request.get_json(silent=True) or {}
    cep = frete.limpar_cep(dados.get("cep"))
    if not cep:
        return jsonify(erro="CEP inválido."), 400
    produto_id = dados.get("produto_id")
    if produto_id:  # simulação na página do produto
        p = db.session.get(Produto, int(produto_id))
        if p is None:
            return jsonify(erro="Produto não encontrado."), 404
        qtd = max(1, int(dados.get("quantidade") or 1))
        subtotal, peso = p.preco_para(qtd) * qtd, (p.peso_g or 100) * qtd
    else:
        r = carrinho.resumo()
        subtotal, peso = r.subtotal, r.peso_g
    opcoes = frete.calcular_opcoes(cep, subtotal, peso)
    return jsonify(opcoes=[o.to_dict() for o in opcoes])


# ------------------------------------------------------------------ checkout

CAMPOS_CLIENTE = ("nome", "email", "telefone", "documento", "cep", "endereco", "numero",
                  "complemento", "bairro", "cidade", "uf")


def _metodos_pagamento():
    metodos = []
    if pagamento.mp_ativo():
        metodos.append(("pix_mp", "PIX (QR code, confirmação automática)"))
    if config_loja.obter("chave_pix"):
        metodos.append(("pix_manual", "PIX pela chave da loja (envie o comprovante)"))
    return metodos


@bp.route("/finalizar", methods=["GET", "POST"])
@limiter.limit("15 per minute", methods=["POST"])
def finalizar():
    r = carrinho.resumo()
    if r.vazio:
        flash("Seu carrinho está vazio.", "erro")
        return redirect(url_for("loja.catalogo"))
    metodos = _metodos_pagamento()
    form = {c: (request.form.get(c) or "").strip() for c in CAMPOS_CLIENTE}
    if request.method == "GET" and current_user.is_authenticated:
        form = {c: getattr(current_user, c, "") or "" for c in CAMPOS_CLIENTE}

    erros = []
    if request.method == "POST":
        form["email"] = form["email"].lower()
        form["cep"] = frete.limpar_cep(form["cep"]) or ""
        form["telefone"] = re.sub(r"\D", "", form["telefone"])
        form["documento"] = re.sub(r"\D", "", form["documento"])
        form["uf"] = form["uf"].upper()[:2]
        entrega_id = request.form.get("entrega", "")
        metodo = request.form.get("pagamento", "")

        if not form["nome"] or len(form["nome"]) < 3:
            erros.append("Informe seu nome completo.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", form["email"]):
            erros.append("Informe um e-mail válido.")
        if len(form["telefone"]) < 10:
            erros.append("Informe um telefone/WhatsApp com DDD.")
        if not form["cep"]:
            erros.append("Informe um CEP válido.")
        if metodo not in dict(metodos):
            erros.append("Escolha a forma de pagamento.")

        opcao = None
        if form["cep"]:
            opcao = frete.encontrar(frete.calcular_opcoes(form["cep"], r.subtotal, r.peso_g), entrega_id)
            if opcao is None:
                erros.append("Escolha uma opção de entrega válida para o seu CEP.")
        if opcao and opcao.id != "retirada":
            for campo, rotulo in (("endereco", "endereço"), ("numero", "número"), ("cidade", "cidade"), ("uf", "UF")):
                if not form[campo]:
                    erros.append(f"Informe o {rotulo} de entrega.")

        if not erros:
            try:
                pedido = pedidos.criar(r, form, opcao, metodo,
                                       current_user if current_user.is_authenticated else None)
            except pedidos.ErroPedido as e:
                erros.append(str(e))
            else:
                if metodo == "pix_mp":
                    try:
                        copia, qr, pid = pagamento.criar_pix(pedido)
                        pedido.pix_copia_cola, pedido.pix_qr_base64, pedido.mp_payment_id = copia, qr, pid
                        db.session.commit()
                    except RuntimeError:
                        flash("O pedido foi registrado, mas não conseguimos gerar o PIX agora. "
                              "Fale com a gente pelo WhatsApp para concluir.", "erro")
                carrinho.limpar()
                pedidos.notificar_novo(pedido)
                return redirect(url_for("loja.pedido", codigo=pedido.codigo, t=pedido.token_acesso))

    return render_template("loja/finalizar.html", r=r, form=form, metodos=metodos, erros=erros,
                           entrega_sel=request.form.get("entrega", ""),
                           pagamento_sel=request.form.get("pagamento", metodos[0][0] if metodos else ""))


def _pedido_autorizado(codigo):
    pedido = Pedido.query.filter_by(codigo=codigo).first_or_404()
    token = request.args.get("t", "")
    if token and hmac.compare_digest(token, pedido.token_acesso):
        return pedido
    if current_user.is_authenticated and (current_user.is_admin or pedido.usuario_id == current_user.id):
        return pedido
    abort(404)


@bp.route("/pedido/<codigo>")
def pedido(codigo):
    p = _pedido_autorizado(codigo)
    return render_template("loja/pedido.html", pedido=p)


@bp.route("/pedido/<codigo>/status")
@limiter.limit("30 per minute")
def pedido_status(codigo):
    p = _pedido_autorizado(codigo)
    if p.status == "aguardando_pagamento" and p.pagamento == "pix_mp" and p.mp_payment_id and pagamento.mp_ativo():
        from .webhooks import aplicar_pagamento
        try:
            aplicar_pagamento(p.mp_payment_id)
        except Exception as e:  # noqa: BLE001
            current_app.logger.warning("Consulta de pagamento falhou: %s", e)
    return jsonify(status=p.status, rotulo=p.status_rotulo)
