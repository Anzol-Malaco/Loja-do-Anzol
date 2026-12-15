"""Carrinho guardado na sessão: {produto_id: quantidade}. Preços sempre vêm do banco."""
from dataclasses import dataclass, field

from flask import session

from ..extensions import db
from ..models import Produto
from . import config_loja

CHAVE = "carrinho"
MAX_QTD = 999


@dataclass
class Linha:
    produto: Produto
    quantidade: int
    preco_unit: int
    subtotal: int
    preco_cheio: int


@dataclass
class Resumo:
    linhas: list = field(default_factory=list)
    subtotal: int = 0
    quantidade_total: int = 0
    peso_g: int = 0
    avisos: list = field(default_factory=list)

    @property
    def vazio(self):
        return not self.linhas

    @property
    def desconto_pix(self):
        pct = config_loja.obter_float("pix_desconto_pct", 0)
        return int(round(self.subtotal * pct / 100))


def _bruto():
    dados = session.get(CHAVE) or {}
    return {str(k): int(v) for k, v in dados.items() if int(v) > 0}


def _salvar(dados):
    session[CHAVE] = dados
    session.modified = True


def adicionar(produto_id, quantidade=1):
    dados = _bruto()
    atual = dados.get(str(produto_id), 0)
    dados[str(produto_id)] = max(1, min(MAX_QTD, atual + int(quantidade)))
    _salvar(dados)


def definir(produto_id, quantidade):
    dados = _bruto()
    quantidade = int(quantidade)
    if quantidade <= 0:
        dados.pop(str(produto_id), None)
    else:
        dados[str(produto_id)] = min(MAX_QTD, quantidade)
    _salvar(dados)


def limpar():
    session.pop(CHAVE, None)


def contar():
    return sum(_bruto().values())


def resumo():
    """Monta o carrinho a partir do banco, descartando o que não está mais disponível."""
    dados = _bruto()
    r = Resumo()
    if not dados:
        return r
    produtos = {p.id: p for p in db.session.query(Produto).filter(Produto.id.in_([int(k) for k in dados])).all()}
    alterado = False
    for pid_str, qtd in list(dados.items()):
        p = produtos.get(int(pid_str))
        if p is None or not p.disponivel:
            dados.pop(pid_str)
            alterado = True
            r.avisos.append(f"{p.nome if p else 'Um produto'} saiu do carrinho porque não está mais disponível.")
            continue
        if p.estoque is not None and qtd > p.estoque:
            qtd = p.estoque
            dados[pid_str] = qtd
            alterado = True
            r.avisos.append(f"Só temos {qtd} un. de {p.nome}; ajustamos a quantidade.")
        unit = p.preco_para(qtd)
        sub = unit * qtd
        r.linhas.append(Linha(p, qtd, unit, sub, p.preco_centavos))
        r.subtotal += sub
        r.quantidade_total += qtd
        r.peso_g += (p.peso_g or 100) * qtd
    if alterado:
        _salvar(dados)
    r.linhas.sort(key=lambda l: l.produto.nome)
    return r
