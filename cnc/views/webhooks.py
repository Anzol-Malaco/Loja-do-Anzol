from flask import Blueprint, current_app, request

from ..models import Pedido
from ..services import pagamento, pedidos

bp = Blueprint("webhooks", __name__, url_prefix="/webhooks")


def aplicar_pagamento(payment_id):
    """Consulta o pagamento na API do Mercado Pago e atualiza o pedido correspondente."""
    dados = pagamento.consultar(payment_id)
    pedido = Pedido.query.filter_by(codigo=dados.get("external_reference")).first()
    if pedido is None:
        return None
    status = dados.get("status")
    valor = int(round(float(dados.get("transaction_amount") or 0) * 100))
    if status == "approved" and pedido.status == "aguardando_pagamento":
        if valor != pedido.total_centavos:
            current_app.logger.error("Valor pago (%s) difere do pedido %s (%s)", valor, pedido.codigo,
                                     pedido.total_centavos)
            return pedido
        pedido.mp_payment_id = str(payment_id)
        pedidos.mudar_status(pedido, "pago")
    elif status in ("cancelled", "rejected", "expired") and pedido.status == "aguardando_pagamento":
        pedidos.mudar_status(pedido, "cancelado")
    return pedido


@bp.post("/mercadopago")
def mercadopago():
    corpo = request.get_json(silent=True) or {}
    tipo = corpo.get("type") or request.args.get("type") or request.args.get("topic")
    data_id = (corpo.get("data") or {}).get("id") or request.args.get("data.id") or request.args.get("id")
    if tipo != "payment" or not data_id:
        return "", 200
    if not pagamento.assinatura_valida(request, data_id):
        current_app.logger.warning("Webhook Mercado Pago com assinatura inválida")
        return "", 401
    if not pagamento.mp_ativo():
        return "", 200
    try:
        aplicar_pagamento(data_id)
    except Exception as e:  # noqa: BLE001 - devolve 500 para o Mercado Pago tentar de novo
        current_app.logger.error("Erro processando webhook %s: %s", data_id, e)
        return "", 500
    return "", 200
