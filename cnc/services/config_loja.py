"""Configurações editáveis pelo painel (tabela Configuracao) com valores padrão."""
from ..extensions import db
from ..models import Configuracao

# chave: (valor padrão, rótulo, tipo)
PADROES = {
    "cep_origem": ("32115190", "CEP de origem (loja/galpão)", "cep"),
    "endereco_retirada": ("Contagem/MG — endereço enviado após a confirmação", "Endereço para retirada", "texto"),
    "whatsapp": ("", "WhatsApp da loja (só números, com DDD, ex.: 5531999999999)", "texto"),
    "chave_pix": ("", "Chave PIX para pagamento manual", "texto"),
    "pix_desconto_pct": ("5", "Desconto no PIX (%)", "numero"),
    "pedido_minimo": ("0", "Valor mínimo do pedido (R$)", "dinheiro"),
    "raio_local_km": ("25", "Raio da entrega local (km)", "numero"),
    "frete_local_base": ("15.00", "Entrega local: valor base (R$)", "dinheiro"),
    "frete_local_por_km": ("0.00", "Entrega local: adicional por km acima de 5 km (R$)", "dinheiro"),
    "frete_gratis_local": ("300.00", "Entrega local grátis acima de (R$, 0 = nunca)", "dinheiro"),
    "cidades_entrega_local": ("Contagem, Belo Horizonte, Betim, Ibirité",
                              "Cidades com entrega local quando não der para medir a distância "
                              "(separadas por vírgula; use Cidade/UF se for de outro estado)", "texto"),
    "prazo_local":("Mesmo dia para pedidos pagos até 14h", "Texto do prazo da entrega local", "texto"),
    "retirada_ativa": ("1", "Permitir retirada no local (1 = sim, 0 = não)", "numero"),
    "frete_nacional_fixo": ("", "Frete nacional fixo (R$) quando o Melhor Envio não estiver configurado; vazio = desativado", "dinheiro"),
    "embalagem_cm": ("20x12x5", "Embalagem padrão (C x L x A, em cm)", "texto"),
    "cnpj": ("", "CNPJ exibido no rodapé", "texto"),
    "instagram": ("", "Instagram (usuário, sem @)", "texto"),
}


def todas():
    salvas = {c.chave: c.valor for c in Configuracao.query.all()}
    return {k: salvas.get(k, v[0]) for k, v in PADROES.items()}


def obter(chave):
    c = db.session.get(Configuracao, chave)
    if c is not None:
        return c.valor
    return PADROES.get(chave, ("",))[0]


def obter_float(chave, padrao=0.0):
    try:
        return float(str(obter(chave)).replace(",", "."))
    except (TypeError, ValueError):
        return padrao


def obter_centavos(chave):
    return int(round(obter_float(chave) * 100))


def salvar(dados: dict):
    for chave, valor in dados.items():
        if chave not in PADROES:
            continue
        c = db.session.get(Configuracao, chave)
        if c is None:
            c = Configuracao(chave=chave)
            db.session.add(c)
        c.valor = (valor or "").strip()
    db.session.commit()
