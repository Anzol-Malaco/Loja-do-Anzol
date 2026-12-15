"""Opções de entrega: retirada, entrega local por distância e envio nacional (Melhor Envio)."""
import math
import re
from dataclasses import asdict, dataclass

import requests
from flask import current_app

from ..extensions import db
from ..models import CEPCache
from . import config_loja

TIMEOUT = 6


@dataclass
class Opcao:
    id: str
    nome: str
    prazo: str
    valor: int  # centavos

    def to_dict(self):
        return asdict(self)


def limpar_cep(cep):
    digitos = re.sub(r"\D", "", str(cep or ""))
    return digitos if len(digitos) == 8 else None


def _coordenadas(cep):
    cache = db.session.get(CEPCache, cep)
    if cache:
        return cache.lat, cache.lng
    for tentativa in (cep, cep[:5] + "000"):
        try:
            r = requests.get(f"https://cep.awesomeapi.com.br/json/{tentativa}", timeout=TIMEOUT)
            if r.status_code == 200:
                d = r.json()
                lat, lng = float(d["lat"]), float(d["lng"])
                db.session.add(CEPCache(cep=cep, lat=lat, lng=lng))
                db.session.commit()
                return lat, lng
        except (requests.RequestException, KeyError, ValueError, TypeError) as e:
            current_app.logger.warning("Falha ao geolocalizar CEP %s: %s", tentativa, e)
    return None


def distancia_km(cep_a, cep_b):
    a, b = _coordenadas(cep_a), _coordenadas(cep_b)
    if not a or not b:
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    # Distância em linha reta x 1,3 para aproximar o trajeto por ruas
    return round(6371 * 2 * math.asin(math.sqrt(h)) * 1.3, 1)


def _embalagem():
    try:
        c, l, a = (float(x) for x in config_loja.obter("embalagem_cm").lower().split("x"))
        return c, l, a
    except ValueError:
        return 20.0, 12.0, 5.0


def _melhor_envio(cep_destino, subtotal, peso_g):
    cfg = current_app.config
    token = cfg.get("MELHOR_ENVIO_TOKEN")
    if not token:
        return None
    c, l, a = _embalagem()
    corpo = {
        "from": {"postal_code": config_loja.obter("cep_origem")},
        "to": {"postal_code": cep_destino},
        "volumes": [{"height": a, "width": l, "length": c, "weight": max(0.1, peso_g / 1000)}],
        "options": {"insurance_value": round(subtotal / 100, 2), "receipt": False, "own_hand": False},
    }
    try:
        r = requests.post(
            f"{cfg['MELHOR_ENVIO_URL']}/api/v2/me/shipment/calculate",
            json=corpo,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": f"CNC Imports ({cfg.get('MELHOR_ENVIO_CONTATO') or 'loja'})",
            },
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        cotacoes = r.json()
    except (requests.RequestException, ValueError) as e:
        current_app.logger.error("Melhor Envio indisponível: %s", e)
        return []
    opcoes = []
    for q in cotacoes:
        if q.get("error"):
            continue
        preco = q.get("custom_price") or q.get("price")
        dias = q.get("custom_delivery_time") or q.get("delivery_time")
        if preco is None:
            continue
        empresa = (q.get("company") or {}).get("name", "")
        opcoes.append(Opcao(
            id=f"me:{q['id']}",
            nome=f"{empresa} {q.get('name', '')}".strip(),
            prazo=f"{dias} dias úteis após o envio" if dias else "",
            valor=int(round(float(preco) * 100)),
        ))
    return sorted(opcoes, key=lambda o: o.valor)


def calcular_opcoes(cep_destino, subtotal, peso_g):
    """Lista de Opcao para o CEP. Sempre recalculada no servidor."""
    cep = limpar_cep(cep_destino)
    if not cep:
        return []
    opcoes = []
    origem = limpar_cep(config_loja.obter("cep_origem"))

    if config_loja.obter("retirada_ativa") == "1":
        opcoes.append(Opcao("retirada", "Retirar no local", config_loja.obter("endereco_retirada"), 0))

    dist = distancia_km(origem, cep) if origem else None
    raio = config_loja.obter_float("raio_local_km", 0)
    if dist is not None and dist <= raio:
        valor = config_loja.obter_centavos("frete_local_base")
        valor += int(max(0.0, dist - 5) * config_loja.obter_centavos("frete_local_por_km"))
        gratis = config_loja.obter_centavos("frete_gratis_local")
        if gratis and subtotal >= gratis:
            valor = 0
        opcoes.append(Opcao("local", f"Entrega expressa ({dist:g} km)", config_loja.obter("prazo_local"), valor))

    nacionais = _melhor_envio(cep, subtotal, peso_g)
    if nacionais:
        opcoes.extend(nacionais)
    elif nacionais is None:
        fixo = config_loja.obter("frete_nacional_fixo").strip()
        if fixo:
            opcoes.append(Opcao("nacional", "Envio pelos Correios", "Prazo informado com o código de rastreio",
                                config_loja.obter_centavos("frete_nacional_fixo")))
    return opcoes


def encontrar(opcoes, opcao_id):
    return next((o for o in opcoes if o.id == opcao_id), None)
