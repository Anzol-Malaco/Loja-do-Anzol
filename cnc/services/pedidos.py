"""Criação e mudança de status de pedidos."""
from contextlib import nullcontext

from flask import current_app, has_request_context, url_for

from ..extensions import db
from ..models import ItemPedido, Pedido, Produto
from . import config_loja, email


class ErroPedido(Exception):
    pass


def criar(resumo, cliente: dict, opcao, metodo_pagamento, usuario=None):
    """Cria o pedido a partir do carrinho já validado. `cliente` traz nome, e-mail, endereço etc."""
    if resumo.vazio:
        raise ErroPedido("Seu carrinho está vazio.")
    minimo = config_loja.obter_centavos("pedido_minimo")
    if minimo and resumo.subtotal < minimo:
        raise ErroPedido("O pedido não atingiu o valor mínimo.")

    desconto = resumo.desconto_pix if metodo_pagamento in ("pix_mp", "pix_manual") else 0
    pedido = Pedido(
        usuario_id=usuario.id if usuario else None,
        entrega_id=opcao.id,
        entrega_nome=opcao.nome,
        entrega_prazo=opcao.prazo,
        pagamento=metodo_pagamento,
        subtotal_centavos=resumo.subtotal,
        desconto_centavos=desconto,
        frete_centavos=opcao.valor,
        total_centavos=resumo.subtotal - desconto + opcao.valor,
        **cliente,
    )
    for linha in resumo.linhas:
        # Trava a linha do produto para não vender o mesmo estoque duas vezes
        p = db.session.query(Produto).filter_by(id=linha.produto.id).with_for_update().one()
        if p.estoque is not None:
            if p.estoque < linha.quantidade:
                db.session.rollback()
                raise ErroPedido(f"Estoque insuficiente para {p.nome}.")
            p.estoque -= linha.quantidade
        pedido.itens.append(ItemPedido(
            produto_id=p.id, sku=p.sku, nome=p.nome, quantidade=linha.quantidade,
            preco_unit_centavos=linha.preco_unit, subtotal_centavos=linha.subtotal,
        ))
    db.session.add(pedido)
    db.session.commit()
    return pedido


def _contexto_urls():
    """Permite gerar links absolutos também fora de uma requisição (CLI, tarefas)."""
    if has_request_context():
        return nullcontext()
    return current_app.test_request_context(base_url=current_app.config["SITE_URL"])


def link_publico(pedido):
    with _contexto_urls():
        return url_for("loja.pedido", codigo=pedido.codigo, t=pedido.token_acesso, _external=True)


def notificar_novo(pedido):
    with _contexto_urls():
        _notificar_novo(pedido)


def _notificar_novo(pedido):
    link = link_publico(pedido)
    email.enviar(pedido.email, f"Recebemos seu pedido {pedido.codigo}", "pedido_recebido", pedido=pedido, link=link)
    email.avisar_loja(f"Novo pedido {pedido.codigo} — {pedido.nome}", "pedido_loja", pedido=pedido)


def mudar_status(pedido, novo_status, rastreio=None):
    anterior = pedido.status
    if novo_status == anterior and not rastreio:
        return
    if novo_status == "cancelado" and anterior != "cancelado":
        for item in pedido.itens:
            if item.produto and item.produto.estoque is not None:
                item.produto.estoque += item.quantidade
    pedido.status = novo_status
    if rastreio is not None:
        pedido.rastreio = rastreio.strip() or None
    db.session.commit()
    if novo_status != anterior:
        with _contexto_urls():
            _avisar_status(pedido, novo_status)


def _avisar_status(pedido, novo_status):
    email.enviar(pedido.email, f"Pedido {pedido.codigo}: {pedido.status_rotulo}", "pedido_status",
                 pedido=pedido, link=link_publico(pedido))
    if novo_status == "pago":
        email.avisar_loja(f"Pagamento confirmado: pedido {pedido.codigo}", "pedido_loja", pedido=pedido)
