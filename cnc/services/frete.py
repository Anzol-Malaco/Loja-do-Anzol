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


HEADERS = {"User-Agent": "CNC-Imports-Loja/1.0", "Accept": "application/json"}

# Cache em memória das consultas de CEP bem-sucedidas (falhas não são guardadas)
_info_cep = {}


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _get_json(url):
    try:
        r = requests.get(url, timeout=TIMEOUT, headers=HEADERS)
    except requests.RequestException as e:
        current_app.logger.warning("Consulta de CEP falhou (%s): %s", url, e)
        return None
    if r.status_code != 200:
        current_app.logger.warning("Consulta de CEP recusada (%s): HTTP %s %s", url, r.status_code, r.text[:120])
        return None
    try:
        d = r.json()
    except ValueError:
        current_app.logger.warning("Consulta de CEP devolveu resposta inválida (%s)", url)
        return None
    return d if isinstance(d, dict) and not d.get("erro") else None


def consultar_cep(cep):
    """Cidade, UF e (se possível) coordenadas do CEP, tentando três serviços públicos."""
    if cep in _info_cep:
        return _info_cep[cep]
    info = {"cidade": None, "uf": None, "lat": None, "lng": None}

    d = _get_json(f"https://cep.awesomeapi.com.br/json/{cep}")
    if d:
        info.update(cidade=d.get("city"), uf=d.get("state"), lat=_float(d.get("lat")), lng=_float(d.get("lng")))

    if info["lat"] is None or not info["cidade"]:
        d = _get_json(f"https://brasilapi.com.br/api/cep/v2/{cep}")
        if d:
            coords = (d.get("location") or {}).get("coordinates") or {}
            info["cidade"] = info["cidade"] or d.get("city")
            info["uf"] = info["uf"] or d.get("state")
            if info["lat"] is None:
                info["lat"], info["lng"] = _float(coords.get("latitude")), _float(coords.get("longitude"))

    if not info["cidade"]:
        d = _get_json(f"https://viacep.com.br/ws/{cep}/json/")
        if d:
            info.update(cidade=d.get("localidade"), uf=d.get("uf"))

    if info["cidade"]:
        _info_cep[cep] = info
    return info


def _coordenadas(cep):
    cache = db.session.get(CEPCache, cep)
    if cache:
        return cache.lat, cache.lng
    info = consultar_cep(cep)
    if info["lat"] is None or info["lng"] is None:
        return None
    db.session.add(CEPCache(cep=cep, lat=info["lat"], lng=info["lng"]))
    db.session.commit()
    return info["lat"], info["lng"]


def _normalizar(texto):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return " ".join(t.lower().split())


def cidade_atendida(cep_destino, cep_origem):
    """Plano B quando não há distância: o CEP está numa das cidades da entrega local?"""
    destino = consultar_cep(cep_destino)
    if not destino["cidade"]:
        return None
    uf_origem = consultar_cep(cep_origem)["uf"] if cep_origem else None
    for item in config_loja.obter("cidades_entrega_local").split(","):
        nome, _, uf = item.partition("/")
        if not nome.strip():
            continue
        uf = (uf.strip() or uf_origem or "").upper()
        if _normalizar(nome) == _normalizar(destino["cidade"]) and (not uf or uf == (destino["uf"] or "").upper()):
            return destino["cidade"]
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
    gratis = config_loja.obter_centavos("frete_gratis_local")
    valor = config_loja.obter_centavos("frete_local_base")
    if dist is not None:
        if dist <= raio:
            valor += int(max(0.0, dist - 5) * config_loja.obter_centavos("frete_local_por_km"))
            if gratis and subtotal >= gratis:
                valor = 0
            opcoes.append(Opcao("local", f"Entrega expressa ({dist:g} km)", config_loja.obter("prazo_local"), valor))
    else:
        # Sem coordenadas (serviço de CEP fora do ar): decide pela cidade, com o valor base
        cidade = cidade_atendida(cep, origem)
        if cidade:
            if gratis and subtotal >= gratis:
                valor = 0
            opcoes.append(Opcao("local", f"Entrega expressa ({cidade})", config_loja.obter("prazo_local"), valor))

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
