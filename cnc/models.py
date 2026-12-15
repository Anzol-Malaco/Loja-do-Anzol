"""Modelos do banco. Valores em dinheiro são sempre inteiros em centavos."""
import secrets
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def agora():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Vocabulário controlado dos filtros técnicos (slug -> rótulo)
MATERIAIS = {
    "mdf": "MDF",
    "madeira": "Madeira maciça",
    "compensado": "Compensado",
    "acrilico": "Acrílico",
    "aluminio": "Alumínio",
    "acm": "ACM",
    "plastico": "PVC / plásticos",
}
OPERACOES = {
    "recorte": "Recorte",
    "desbaste": "Desbaste",
    "acabamento": "Acabamento",
    "gravacao": "Gravação em V",
    "relevo3d": "Relevo 3D",
    "chanfro": "Chanfro / perfil",
}
DESENHOS = {
    "topo": "Fresa de topo",
    "desbaste": "Fresa de desbaste",
    "vbit": "V-bit",
    "ballnose": "Ball nose",
    "chanfro": "Chanfro",
    "tupia": "Fresa para tupia",
    "pinca": "Pinça",
    "acessorio": "Acessório",
}

STATUS_PEDIDO = {
    "aguardando_pagamento": "Aguardando pagamento",
    "pago": "Pagamento confirmado",
    "em_separacao": "Em separação",
    "enviado": "Enviado",
    "entregue": "Entregue",
    "cancelado": "Cancelado",
}


class Configuracao(db.Model):
    chave = db.Column(db.String(60), primary_key=True)
    valor = db.Column(db.String(500), nullable=False, default="")


class CEPCache(db.Model):
    cep = db.Column(db.String(8), primary_key=True)
    lat = db.Column(db.Float, nullable=False)
    lng = db.Column(db.Float, nullable=False)
    consultado_em = db.Column(db.DateTime, default=agora)


class Categoria(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(60), unique=True, nullable=False)
    nome = db.Column(db.String(80), nullable=False)
    desenho = db.Column(db.String(20), default="acessorio")
    ordem = db.Column(db.Integer, default=0)

    produtos = db.relationship("Produto", back_populates="categoria", lazy="dynamic")


class Produto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(40), unique=True, nullable=False)
    slug = db.Column(db.String(160), unique=True, nullable=False, index=True)
    nome = db.Column(db.String(160), nullable=False)
    descricao = db.Column(db.Text, default="")
    categoria_id = db.Column(db.Integer, db.ForeignKey("categoria.id"), index=True)
    preco_centavos = db.Column(db.Integer, nullable=False, default=0)
    estoque = db.Column(db.Integer)  # None = não controla estoque
    ativo = db.Column(db.Boolean, default=True, index=True)
    destaque = db.Column(db.Boolean, default=False)
    imagem = db.Column(db.String(300))  # nome do arquivo enviado ou URL
    desenho = db.Column(db.String(20), default="topo")

    # Especificação técnica (alimenta os filtros)
    diametro_mm = db.Column(db.Float, index=True)
    haste_mm = db.Column(db.Float, index=True)
    corte_mm = db.Column(db.Float)
    total_mm = db.Column(db.Float)
    cortes = db.Column(db.Integer)
    geometria = db.Column(db.String(60))   # ex.: up/down, helicoidal, reto
    angulo = db.Column(db.Integer)         # V-bits e chanfros
    material_ferramenta = db.Column(db.String(60))
    materiais = db.Column(db.String(200), default="")   # slugs separados por vírgula
    operacoes = db.Column(db.String(200), default="")   # slugs separados por vírgula
    parametros = db.Column(db.String(300))  # rotação/avanço sugeridos

    # Envio
    peso_g = db.Column(db.Integer, default=100)

    criado_em = db.Column(db.DateTime, default=agora)
    atualizado_em = db.Column(db.DateTime, default=agora, onupdate=agora)

    categoria = db.relationship("Categoria", back_populates="produtos")
    faixas = db.relationship(
        "FaixaPreco", order_by="FaixaPreco.qtd_min", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def lista_materiais(self):
        return [m for m in (self.materiais or "").split(",") if m]

    @property
    def lista_operacoes(self):
        return [o for o in (self.operacoes or "").split(",") if o]

    @property
    def disponivel(self):
        return self.ativo and (self.estoque is None or self.estoque > 0)

    def preco_para(self, quantidade):
        """Preço unitário em centavos considerando as faixas por quantidade."""
        preco = self.preco_centavos
        for faixa in self.faixas:
            if quantidade >= faixa.qtd_min:
                preco = min(preco, faixa.preco_centavos)
        return preco

    def resumo_tecnico(self):
        partes = []
        if self.angulo and self.desenho in ("vbit", "chanfro"):
            partes.append(f"{self.angulo}°")
        if self.diametro_mm:
            d = f"Ø{_num(self.diametro_mm)}"
            if self.corte_mm:
                d += f" × {_num(self.corte_mm)} mm"
            else:
                d += " mm"
            partes.append(d)
        if self.haste_mm:
            partes.append(f"haste {_num(self.haste_mm)}")
        mats = [MATERIAIS.get(m, m) for m in self.lista_materiais[:2]]
        if mats:
            partes.append(", ".join(mats))
        return " · ".join(partes)


def _num(v):
    return f"{v:g}".replace(".", ",")


class FaixaPreco(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    produto_id = db.Column(db.Integer, db.ForeignKey("produto.id"), nullable=False)
    qtd_min = db.Column(db.Integer, nullable=False)
    preco_centavos = db.Column(db.Integer, nullable=False)


class Usuario(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    nome = db.Column(db.String(120), nullable=False)
    senha_hash = db.Column(db.String(256), nullable=False)
    telefone = db.Column(db.String(20))
    tipo = db.Column(db.String(2), default="pf")  # pf | pj
    documento = db.Column(db.String(20))  # CPF ou CNPJ, só dígitos
    empresa = db.Column(db.String(160))
    cep = db.Column(db.String(8))
    endereco = db.Column(db.String(200))
    numero = db.Column(db.String(20))
    complemento = db.Column(db.String(100))
    bairro = db.Column(db.String(100))
    cidade = db.Column(db.String(100))
    uf = db.Column(db.String(2))
    is_admin = db.Column(db.Boolean, default=False)
    criado_em = db.Column(db.DateTime, default=agora)

    pedidos = db.relationship("Pedido", back_populates="usuario", order_by="Pedido.criado_em.desc()", lazy="dynamic")

    def set_senha(self, senha):
        self.senha_hash = generate_password_hash(senha)

    def verificar_senha(self, senha):
        return check_password_hash(self.senha_hash, senha)


def _codigo_pedido():
    alfabeto = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alfabeto) for _ in range(7))


class Pedido(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(12), unique=True, nullable=False, default=_codigo_pedido, index=True)
    token_acesso = db.Column(db.String(64), nullable=False, default=lambda: secrets.token_urlsafe(24))
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuario.id"), index=True)

    nome = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), nullable=False)
    telefone = db.Column(db.String(20), nullable=False)
    documento = db.Column(db.String(20))
    cep = db.Column(db.String(8), nullable=False)
    endereco = db.Column(db.String(200))
    numero = db.Column(db.String(20))
    complemento = db.Column(db.String(100))
    bairro = db.Column(db.String(100))
    cidade = db.Column(db.String(100))
    uf = db.Column(db.String(2))

    entrega_id = db.Column(db.String(40), nullable=False)
    entrega_nome = db.Column(db.String(120), nullable=False)
    entrega_prazo = db.Column(db.String(80))
    pagamento = db.Column(db.String(20), nullable=False)  # pix_mp | pix_manual

    subtotal_centavos = db.Column(db.Integer, nullable=False)
    desconto_centavos = db.Column(db.Integer, nullable=False, default=0)
    frete_centavos = db.Column(db.Integer, nullable=False, default=0)
    total_centavos = db.Column(db.Integer, nullable=False)

    status = db.Column(db.String(30), nullable=False, default="aguardando_pagamento", index=True)
    mp_payment_id = db.Column(db.String(40))
    pix_copia_cola = db.Column(db.Text)
    pix_qr_base64 = db.Column(db.Text)
    rastreio = db.Column(db.String(80))
    observacoes = db.Column(db.Text)
    criado_em = db.Column(db.DateTime, default=agora, index=True)
    atualizado_em = db.Column(db.DateTime, default=agora, onupdate=agora)

    usuario = db.relationship("Usuario", back_populates="pedidos")
    itens = db.relationship("ItemPedido", cascade="all, delete-orphan", lazy="selectin")

    @property
    def status_rotulo(self):
        return STATUS_PEDIDO.get(self.status, self.status)


class ItemPedido(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pedido_id = db.Column(db.Integer, db.ForeignKey("pedido.id"), nullable=False, index=True)
    produto_id = db.Column(db.Integer, db.ForeignKey("produto.id"))
    sku = db.Column(db.String(40))
    nome = db.Column(db.String(160), nullable=False)
    quantidade = db.Column(db.Integer, nullable=False)
    preco_unit_centavos = db.Column(db.Integer, nullable=False)
    subtotal_centavos = db.Column(db.Integer, nullable=False)

    produto = db.relationship("Produto")
