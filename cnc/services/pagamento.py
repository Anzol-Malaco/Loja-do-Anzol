"""PIX pelo Mercado Pago (API de pagamentos) com conferência no webhook."""
import hashlib
import hmac

import requests
from flask import current_app, url_for

API = "https://api.mercadopago.com"
TIMEOUT = 10


def mp_ativo():
    return bool(current_app.config.get("MP_ACCESS_TOKEN"))


def _headers(extra=None):
    h = {"Authorization": f"Bearer {current_app.config['MP_ACCESS_TOKEN']}"}
    if extra:
        h.update(extra)
    return h


def criar_pix(pedido):
    """Cria o pagamento PIX. Retorna (copia_e_cola, qr_base64, payment_id) ou lança RuntimeError."""
    primeiro, _, resto = pedido.nome.partition(" ")
    corpo = {
        "transaction_amount": round(pedido.total_centavos / 100, 2),
        "payment_method_id": "pix",
        "description": f"Pedido {pedido.codigo} - CNC Imports",
        "external_reference": pedido.codigo,
        "notification_url": current_app.config["SITE_URL"] + url_for("webhooks.mercadopago"),
        "payer": {"email": pedido.email, "first_name": primeiro, "last_name": resto or primeiro},
    }
    try:
        r = requests.post(f"{API}/v1/payments", json=corpo, timeout=TIMEOUT,
                          headers=_headers({"X-Idempotency-Key": f"pedido-{pedido.codigo}"}))
        r.raise_for_status()
        d = r.json()
        dados = d["point_of_interaction"]["transaction_data"]
        return dados["qr_code"], dados["qr_code_base64"], str(d["id"])
    except (requests.RequestException, KeyError, ValueError) as e:
        current_app.logger.error("Erro ao criar PIX no Mercado Pago: %s", e)
        raise RuntimeError("Não foi possível gerar o PIX agora.") from e


def consultar(payment_id):
    r = requests.get(f"{API}/v1/payments/{payment_id}", headers=_headers(), timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def assinatura_valida(req, data_id):
    """Valida o cabeçalho x-signature. Sem segredo configurado, aceita (o pagamento é
    conferido na API de qualquer forma, então uma notificação falsa não aprova nada)."""
    segredo = current_app.config.get("MP_WEBHOOK_SECRET")
    if not segredo:
        return True
    partes = dict(p.split("=", 1) for p in req.headers.get("x-signature", "").split(",") if "=" in p)
    ts, v1 = partes.get("ts"), partes.get("v1")
    if not ts or not v1:
        return False
    manifesto = f"id:{str(data_id).lower()};request-id:{req.headers.get('x-request-id', '')};ts:{ts};"
    esperado = hmac.new(segredo.encode(), manifesto.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, v1)
