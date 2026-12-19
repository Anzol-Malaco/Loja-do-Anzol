import secrets
from datetime import timedelta
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, redirect, render_template, request, send_file,
                   url_for)
from flask_login import current_user
from sqlalchemy import func, or_

from ..extensions import db, limiter
from ..models import (DESENHOS, MATERIAIS, OPERACOES, STATUS_PEDIDO, Categoria, FaixaPreco, Pedido,
                      Produto, agora)
from ..services import config_loja, fotos, pedidos, planilha

bp = Blueprint("admin", __name__, url_prefix="/admin")

@bp.before_request
def exigir_admin():
    if not current_user.is_authenticated:
        return redirect(url_for("conta.entrar", next=request.path))
    if not current_user.is_admin:
        abort(404)


@bp.route("/")
def painel():
    desde = agora() - timedelta(days=30)
    vendas = (db.session.query(func.count(Pedido.id), func.coalesce(func.sum(Pedido.total_centavos), 0))
              .filter(Pedido.criado_em >= desde, Pedido.status.in_(["pago", "em_separacao", "enviado", "entregue"]))
              .one())
    contagem = dict(db.session.query(Pedido.status, func.count(Pedido.id)).group_by(Pedido.status).all())
    recentes = Pedido.query.order_by(Pedido.criado_em.desc()).limit(10).all()
    sem_specs = Produto.query.filter(Produto.ativo.is_(True), Produto.materiais == "").count()
    return render_template("admin/painel.html", vendas=vendas, contagem=contagem, recentes=recentes,
                           sem_specs=sem_specs, total_produtos=Produto.query.count())


# ------------------------------------------------------------------ pedidos

@bp.route("/pedidos")
def pedidos_lista():
    status = request.args.get("status", "")
    q = request.args.get("q", "").strip()
    consulta = Pedido.query
    if status in STATUS_PEDIDO:
        consulta = consulta.filter_by(status=status)
    if q:
        consulta = consulta.filter(or_(Pedido.codigo.ilike(f"%{q}%"), Pedido.nome.ilike(f"%{q}%"),
                                       Pedido.email.ilike(f"%{q}%")))
    pagina = consulta.order_by(Pedido.criado_em.desc()).paginate(
        page=request.args.get("pagina", 1, type=int), per_page=40, error_out=False)
    return render_template("admin/pedidos.html", pagina=pagina, status=status, q=q)


@bp.route("/pedidos/<int:pid>", methods=["GET", "POST"])
def pedido(pid):
    p = db.get_or_404(Pedido, pid)
    if request.method == "POST":
        novo = request.form.get("status")
        if novo not in STATUS_PEDIDO:
            abort(400)
        p.observacoes = (request.form.get("observacoes") or "").strip() or None
        pedidos.mudar_status(p, novo, rastreio=request.form.get("rastreio", ""))
        flash("Pedido atualizado; o cliente foi avisado por e-mail se o status mudou.", "ok")
        return redirect(url_for("admin.pedido", pid=p.id))
    return render_template("admin/pedido.html", p=p, link=pedidos.link_publico(p))


# ------------------------------------------------------------------ produtos

@bp.route("/produtos")
def produtos():
    q = request.args.get("q", "").strip()
    filtro = request.args.get("filtro", "")
    consulta = Produto.query
    if q:
        consulta = consulta.filter(or_(Produto.nome.ilike(f"%{q}%"), Produto.sku.ilike(f"%{q}%")))
    if filtro == "inativos":
        consulta = consulta.filter(Produto.ativo.is_(False))
    elif filtro == "sem-specs":
        consulta = consulta.filter(Produto.materiais == "")
    elif filtro == "sem-estoque":
        consulta = consulta.filter(Produto.estoque <= 0)
    pagina = consulta.order_by(Produto.nome).paginate(
        page=request.args.get("pagina", 1, type=int), per_page=50, error_out=False)
    return render_template("admin/produtos.html", pagina=pagina, q=q, filtro=filtro)


def _float(v):
    try:
        return float(str(v).replace(",", ".")) if str(v).strip() else None
    except ValueError:
        return None


def _int(v):
    f = _float(v)
    return None if f is None else int(f)


def _centavos(v):
    f = _float(v)
    return None if f is None else int(round(f * 100))


@bp.route("/produtos/novo", methods=["GET", "POST"])
@bp.route("/produtos/<int:pid>", methods=["GET", "POST"])
def produto(pid=None):
    p = db.get_or_404(Produto, pid) if pid else Produto(ativo=True, desenho="topo", peso_g=100)
    if request.method == "POST":
        f = request.form
        nome = (f.get("nome") or "").strip()
        preco = _centavos(f.get("preco"))
        if not nome or preco is None:
            flash("Nome e preço são obrigatórios.", "erro")
            return render_template("admin/produto.html", p=p, categorias=Categoria.query.order_by(Categoria.ordem).all())
        if p.id is None:
            p.slug = planilha._slug_unico(nome)  # antes do add: a consulta faria autoflush
            p.sku = "TMP-" + secrets.token_hex(4)
            db.session.add(p)
        elif nome != p.nome:
            p.slug = planilha._slug_unico(nome, p.id)
        p.nome = nome
        p.preco_centavos = preco
        p.categoria_id = _int(f.get("categoria_id"))
        p.descricao = (f.get("descricao") or "").strip()
        p.estoque = _int(f.get("estoque"))
        p.ativo = bool(f.get("ativo"))
        p.destaque = bool(f.get("destaque"))
        p.desenho = f.get("desenho") if f.get("desenho") in DESENHOS else "topo"
        for campo in ("diametro_mm", "haste_mm", "corte_mm", "total_mm"):
            setattr(p, campo, _float(f.get(campo)))
        for campo in ("cortes", "angulo", "peso_g"):
            setattr(p, campo, _int(f.get(campo)))
        for campo in ("geometria", "material_ferramenta", "parametros"):
            setattr(p, campo, (f.get(campo) or "").strip() or None)
        p.materiais = ",".join(m for m in f.getlist("materiais") if m in MATERIAIS)
        p.operacoes = ",".join(o for o in f.getlist("operacoes") if o in OPERACOES)
        p.faixas = [FaixaPreco(qtd_min=q, preco_centavos=c)
                    for q, c in ((5, _centavos(f.get("preco_5"))), (10, _centavos(f.get("preco_10")))) if c]
        foto_antiga = p.imagem
        if f.get("remover_imagem"):
            p.imagem = None
        arquivo = request.files.get("imagem")
        if arquivo and arquivo.filename:
            try:
                p.imagem = fotos.salvar(arquivo)
            except ValueError as e:
                flash(str(e), "erro")
        db.session.flush()
        sku = (f.get("sku") or "").strip()
        if sku and Produto.query.filter(Produto.sku == sku, Produto.id != p.id).first():
            flash(f"O SKU {sku} já é usado por outro produto; mantive o anterior.", "erro")
            sku = ""
        p.sku = sku or (f"CNC-{p.id:04d}" if p.sku.startswith("TMP-") else p.sku)
        db.session.commit()
        if foto_antiga and foto_antiga != p.imagem and not Produto.query.filter_by(imagem=foto_antiga).first():
            fotos.apagar(foto_antiga)
        flash("Produto salvo.", "ok")
        return redirect(url_for("admin.produto", pid=p.id))
    return render_template("admin/produto.html", p=p, categorias=Categoria.query.order_by(Categoria.ordem).all())


@bp.post("/produtos/importar")
@limiter.limit("6 per minute")
def importar():
    arquivo = request.files.get("planilha")
    if not arquivo or not arquivo.filename.lower().endswith(".xlsx"):
        flash("Envie um arquivo .xlsx.", "erro")
        return redirect(url_for("admin.produtos"))
    try:
        r = planilha.importar(arquivo.stream)
    except Exception as e:  # noqa: BLE001 - planilha malformada
        db.session.rollback()
        current_app.logger.exception("Erro ao importar planilha")
        flash(f"Não consegui ler a planilha: {e}", "erro")
        return redirect(url_for("admin.produtos"))
    flash(f"Importação concluída: {r['criados']} criados, {r['atualizados']} atualizados, "
          f"{r['ignorados']} ignorados.", "ok")
    for erro in r["erros"]:
        flash(erro, "erro")
    return redirect(url_for("admin.produtos"))


@bp.route("/produtos/exportar")
def exportar():
    return send_file(planilha.exportar(), as_attachment=True, download_name="produtos-cnc-imports.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ------------------------------------------------------------------ configurações

@bp.route("/configuracoes/testar-bucket", methods=["POST"])
def testar_bucket():
    """Testa o bucket na hora e, se funcionar, passa para ele as fotos iniciais que estão no disco."""
    from ..services import preparo
    erro = fotos.testar_bucket()
    if erro:
        flash(f"O bucket recusou o envio. Erro: {erro}", "erro")
        return redirect(url_for("admin.configuracoes"))
    try:
        n = preparo._reparar_fotos_iniciais()
    except Exception as e:
        db.session.rollback()
        flash(f"O bucket funciona, mas o envio das fotos iniciais falhou: {type(e).__name__}: {e}", "erro")
        return redirect(url_for("admin.configuracoes"))
    flash(f"Bucket funcionando. {n} fotos iniciais enviadas para ele agora." if n
          else "Bucket funcionando. Nenhuma foto inicial estava no disco.", "ok")
    return redirect(url_for("admin.configuracoes"))


@bp.route("/configuracoes", methods=["GET", "POST"])
def configuracoes():
    if request.method == "POST":
        config_loja.salvar({k: request.form.get(k, "") for k in config_loja.PADROES})
        flash("Configurações salvas.", "ok")
        return redirect(url_for("admin.configuracoes"))
    return render_template("admin/configuracoes.html", valores=config_loja.todas(), padroes=config_loja.PADROES,
                           mp=bool(current_app.config.get("MP_ACCESS_TOKEN")),
                           me=bool(current_app.config.get("MELHOR_ENVIO_TOKEN")),
                           smtp=bool(current_app.config.get("MAIL_SERVER")), s3=fotos.usa_bucket())
