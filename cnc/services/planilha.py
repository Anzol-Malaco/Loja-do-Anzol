"""Importação/exportação de produtos em Excel.

Formato novo: uma linha de cabeçalho com as colunas de COLUNAS (as que faltarem são ignoradas).
Formato antigo (categoria, unidade, nome, preco, promocao, imagem) também é aceito: as medidas
são deduzidas do nome do produto e devem ser revisadas no painel.
"""
import io
import re
import unicodedata

from openpyxl import Workbook, load_workbook

from ..extensions import db
from ..models import DESENHOS, MATERIAIS, OPERACOES, Categoria, FaixaPreco, Produto

COLUNAS = [
    "sku", "nome", "categoria", "preco", "estoque", "ativo", "destaque", "desenho",
    "diametro_mm", "haste_mm", "corte_mm", "total_mm", "cortes", "geometria", "angulo",
    "material_ferramenta", "materiais", "operacoes", "parametros", "peso_g",
    "preco_5un", "preco_10un", "imagem", "descricao",
]

CATEGORIAS_PADRAO = [
    ("fresas-de-topo", "Fresas de topo", "topo"),
    ("desbaste", "Desbaste e aplainamento", "desbaste"),
    ("ball-nose-3d", "Ball nose e 3D", "ballnose"),
    ("v-bits", "V-bits e gravação", "vbit"),
    ("tupia-e-perfis", "Tupia, perfis e encaixes", "tupia"),
    ("pincas", "Pinças e fixação", "pinca"),
    ("kits", "Kits", "tupia"),
    ("ferramentas", "Ferramentas e acessórios", "acessorio"),
]


def slugify(texto):
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:150] or "produto"


def garantir_categorias():
    existentes = {c.slug for c in Categoria.query.all()}
    for ordem, (slug, nome, desenho) in enumerate(CATEGORIAS_PADRAO):
        if slug not in existentes:
            db.session.add(Categoria(slug=slug, nome=nome, desenho=desenho, ordem=ordem))
    db.session.commit()


def _categoria(valor):
    if not valor:
        return None
    s = slugify(valor)
    c = Categoria.query.filter((Categoria.slug == s) | (Categoria.nome == str(valor).strip())).first()
    if c is None:
        c = Categoria(slug=s, nome=str(valor).strip(), ordem=99)
        db.session.add(c)
        db.session.flush()
    return c


def _slug_unico(nome, produto_id=None):
    base = slugify(nome)
    slug, n = base, 2
    while True:
        existente = Produto.query.filter_by(slug=slug).first()
        if existente is None or existente.id == produto_id:
            return slug
        slug, n = f"{base}-{n}", n + 1


def _num(v):
    if v is None or str(v).strip() == "":
        return None
    try:
        return float(str(v).replace(",", ".").strip())
    except ValueError:
        return None


def _centavos(v):
    n = _num(v)
    return None if n is None else int(round(n * 100))


def _bool(v, padrao=False):
    if v is None or str(v).strip() == "":
        return padrao
    return str(v).strip().lower() in ("1", "sim", "s", "x", "true", "verdadeiro", "yes")


def _lista(v, vocab):
    itens = [slugify(x).replace("-", "") for x in str(v or "").replace(";", ",").split(",")]
    validos = {slugify(k).replace("-", ""): k for k in vocab}
    validos.update({slugify(r).replace("-", ""): k for k, r in vocab.items()})
    return ",".join(dict.fromkeys(validos[i] for i in itens if i in validos))


# ------------------------------------------------------------------ dedução pelo nome

def _medida(txt):
    return float(txt.replace(",", "."))


def inferir_do_nome(nome, categoria_antiga=""):
    n = nome.lower()
    d = {}
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*x\s*(\d+(?:[.,]\d+)?)(?:\s*x\s*\d+(?:[.,]\d+)?)?\s*mm", n)
    raio = re.search(r"\braio\s*(?:de\s*)?(\d+(?:[.,]\d+)?)", n)
    if raio:
        # "Raio 0,25 mm" descreve a ponta: o diâmetro é o dobro.
        d["diametro_mm"] = round(_medida(raio.group(1)) * 2, 3)
    elif m:
        d["diametro_mm"], d["corte_mm"] = _medida(m.group(1)), _medida(m.group(2))
    else:
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*mm", n)
        if m and "haste" not in n[max(0, m.start() - 8):m.start()] and "pinça" not in n[max(0, m.start() - 8):m.start()]:
            d["diametro_mm"] = _medida(m.group(1))
    m = re.search(r"(?:haste|pin[çc]a)(?:s)?\s*(?:de\s*|p/\s*)?(\d+(?:[.,]\d+)?)", n)
    if m:
        h = _medida(m.group(1))
        d["haste_mm"] = 3.175 if 3.1 <= h <= 3.2 else h
    m = re.search(r"(\d+)\s*cortes?", n)
    if m:
        d["cortes"] = int(m.group(1))
    m = re.search(r"(\d+)\s*(?:[º°]|graus)", n)
    if m:
        d["angulo"] = int(m.group(1))

    def tem(*palavras):
        return any(p in n for p in palavras)

    if categoria_antiga.lower().startswith("ferrament"):
        d.update(categoria="ferramentas", desenho="acessorio")
    elif re.search(r"\ber[-\s]?\d+", n) and tem("pinça", "pinças", "porca"):
        d.update(categoria="pincas", desenho="pinca")
        d.pop("diametro_mm", None)
    elif n.startswith("kit"):
        d.update(categoria="kits", desenho="tupia")
    elif tem("ballnose", "ball nose", "baulada bacia"):
        d.update(categoria="ball-nose-3d", desenho="ballnose", operacoes="relevo3d,acabamento", materiais="madeira,mdf")
    elif tem("v-bit", "vbit", "vinco", "gravação"):
        d.update(categoria="v-bits", desenho="vbit", operacoes="gravacao,chanfro", materiais="mdf,madeira")
    elif tem("desbaste", "pastilha", "lâmina", "lamina"):
        d.update(categoria="desbaste", desenho="desbaste", operacoes="desbaste", materiais="madeira,mdf")
    elif tem("chanfro", "chafro", "rolament", "rabo de andorinha", "sextavado", "diamantada", "quina"):
        d.update(categoria="tupia-e-perfis", desenho="chanfro" if tem("chanfro", "chafro") else "tupia",
                 operacoes="chanfro,acabamento", materiais="madeira,mdf")
    elif "fresa" not in n:
        d.update(categoria="ferramentas", desenho="acessorio")
    else:
        d.update(categoria="fresas-de-topo", desenho="topo", operacoes="recorte")
        if tem("alumínio", "aluminio", "hrc"):
            d["materiais"] = "aluminio,acm"
        elif tem("1 corte") and not tem("updown"):
            d["materiais"] = "acrilico,mdf,plastico"
        elif tem("downcut", "updown"):
            d["materiais"] = "mdf,compensado"
            d["operacoes"] = "recorte,acabamento"
        elif tem("madeira"):
            d["materiais"] = "madeira,mdf"
        elif tem("eva", "borracha"):
            d["materiais"] = "plastico"
        else:
            d["materiais"] = "mdf,madeira"
    if tem("updown", "up/down"):
        d["geometria"] = "up/down (compressão)"
    elif tem("downcut"):
        d["geometria"] = "downcut"
    elif tem("upcut", "helicoidal"):
        d["geometria"] = "helicoidal upcut"
    elif tem("reto", "reta", "paralelo"):
        d["geometria"] = "reto"
    if tem("hrc", "dic", "revestida", "metal duro", "tct"):
        d["material_ferramenta"] = "Metal duro" + (" (TCT)" if "tct" in n else "")
    return d


# ------------------------------------------------------------------ importação

def importar(arquivo):
    """Importa um .xlsx (caminho ou arquivo enviado). Retorna dict com contagens."""
    garantir_categorias()
    wb = load_workbook(arquivo, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    linhas = ws.iter_rows(values_only=True)
    cabecalho = [slugify(c or "").replace("-", "_") for c in next(linhas)]
    legado = "unidade" in cabecalho and "promocao" in cabecalho
    criados = atualizados = ignorados = 0
    erros = []

    for num, valores in enumerate(linhas, start=2):
        row = dict(zip(cabecalho, valores))
        nome = str(row.get("nome") or "").strip()
        if not nome or nome.lower() == "none":
            continue
        try:
            dados = _linha_legado(row, nome) if legado else _linha_nova(row, nome)
        except ValueError as e:
            erros.append(f"Linha {num}: {e}")
            ignorados += 1
            continue

        sku = dados.pop("sku", None)
        p = Produto.query.filter_by(sku=sku).first() if sku else None
        if p is None:
            p = Produto.query.filter_by(nome=nome).first()
        novo = p is None
        if novo:
            p = Produto(sku=sku or f"TMP-{num}", nome=nome, slug=_slug_unico(nome))
            db.session.add(p)
            db.session.flush()
            if not sku:
                p.sku = f"CNC-{p.id:04d}"
        elif sku:
            p.sku = sku
        if p.nome != nome:
            p.nome, p.slug = nome, _slug_unico(nome, p.id)

        faixas = dados.pop("faixas", None)
        cat = dados.pop("categoria", None)
        if cat is not None:
            p.categoria = _categoria(cat)
        for k, v in dados.items():
            setattr(p, k, v)
        if faixas is not None:
            p.faixas = [FaixaPreco(qtd_min=q, preco_centavos=c) for q, c in faixas if c]
        criados += novo
        atualizados += not novo

    db.session.commit()
    return {"criados": criados, "atualizados": atualizados, "ignorados": ignorados, "erros": erros[:20]}


def _linha_legado(row, nome):
    preco = _centavos(row.get("preco"))
    if preco is None:
        raise ValueError(f"preço inválido para '{nome}'")
    d = inferir_do_nome(nome, str(row.get("categoria") or ""))
    d.update(preco_centavos=preco, ativo=preco > 0, destaque=_bool(row.get("promocao")))
    return d


def _linha_nova(row, nome):
    d = {}
    if "sku" in row and row["sku"]:
        d["sku"] = str(row["sku"]).strip()
    if "preco" in row:
        preco = _centavos(row["preco"])
        if preco is None:
            raise ValueError(f"preço inválido para '{nome}'")
        d["preco_centavos"] = preco
    if "categoria" in row:
        d["categoria"] = row["categoria"]
    if "estoque" in row:
        e = _num(row["estoque"])
        d["estoque"] = None if e is None else int(e)
    for campo in ("ativo", "destaque"):
        if campo in row:
            d[campo] = _bool(row[campo], padrao=(campo == "ativo"))
    if "desenho" in row:
        des = slugify(row["desenho"] or "").replace("-", "")
        d["desenho"] = des if des in DESENHOS else "topo"
    for campo in ("diametro_mm", "haste_mm", "corte_mm", "total_mm"):
        if campo in row:
            d[campo] = _num(row[campo])
    for campo in ("cortes", "angulo", "peso_g"):
        if campo in row:
            n = _num(row[campo])
            d[campo] = None if n is None else int(n)
    for campo in ("geometria", "material_ferramenta", "parametros", "imagem", "descricao"):
        if campo in row:
            d[campo] = (str(row[campo]).strip() if row[campo] is not None else None) or None
    if "materiais" in row:
        d["materiais"] = _lista(row["materiais"], MATERIAIS)
    if "operacoes" in row:
        d["operacoes"] = _lista(row["operacoes"], OPERACOES)
    if "preco_5un" in row or "preco_10un" in row:
        d["faixas"] = [(5, _centavos(row.get("preco_5un"))), (10, _centavos(row.get("preco_10un")))]
    return d


# ------------------------------------------------------------------ exportação

def exportar():
    wb = Workbook()
    ws = wb.active
    ws.title = "Produtos"
    ws.append(COLUNAS)
    for p in Produto.query.order_by(Produto.nome).all():
        faixas = {f.qtd_min: f.preco_centavos / 100 for f in p.faixas}
        ws.append([
            p.sku, p.nome, p.categoria.slug if p.categoria else "", p.preco_centavos / 100,
            p.estoque, "sim" if p.ativo else "não", "sim" if p.destaque else "não", p.desenho,
            p.diametro_mm, p.haste_mm, p.corte_mm, p.total_mm, p.cortes, p.geometria, p.angulo,
            p.material_ferramenta, p.materiais, p.operacoes, p.parametros, p.peso_g,
            faixas.get(5), faixas.get(10), p.imagem, p.descricao,
        ])
    ajuda = wb.create_sheet("Como preencher")
    ajuda.append(["Coluna", "O que colocar"])
    for linha in [
        ("sku", "Código único do produto. Deixe vazio em produto novo para gerar automático."),
        ("categoria", "Uma de: " + ", ".join(s for s, _, _ in CATEGORIAS_PADRAO)),
        ("preco", "Preço normal em reais, ex.: 49,90"),
        ("estoque", "Quantidade. Vazio = não controlar estoque"),
        ("ativo / destaque", "sim ou não"),
        ("desenho", "Ilustração usada sem foto: " + ", ".join(DESENHOS)),
        ("materiais", "Separados por vírgula: " + ", ".join(MATERIAIS)),
        ("operacoes", "Separadas por vírgula: " + ", ".join(OPERACOES)),
        ("preco_5un / preco_10un", "Preço unitário a partir de 5 e de 10 unidades (opcional)"),
        ("peso_g", "Peso com embalagem, em gramas (usado no frete)"),
    ]:
        ajuda.append(list(linha))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
