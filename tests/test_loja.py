import re
from pathlib import Path

import pytest

from cnc import create_app, formatar_brl
from cnc.config import TestConfig
from cnc.extensions import db
from cnc.models import FaixaPreco, Pedido, Produto, Usuario
from cnc.services import config_loja, frete, planilha

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture
def app(tmp_path):
    class Cfg(TestConfig):
        UPLOAD_DIR = str(tmp_path / "uploads")
    app = create_app(Cfg)
    with app.app_context():
        planilha.garantir_categorias()
        config_loja.salvar({"chave_pix": "pix@cnc.test", "whatsapp": "5531999999999"})
        cat = planilha._categoria("fresas-de-topo")
        p = Produto(sku="T1", slug="fresa-teste", nome="Fresa Teste 6x22 mm haste 6 mm", preco_centavos=5000,
                    estoque=10, categoria=cat, haste_mm=6, diametro_mm=6, corte_mm=22, materiais="mdf",
                    operacoes="recorte")
        p.faixas = [FaixaPreco(qtd_min=5, preco_centavos=4500)]
        db.session.add(p)
        db.session.add(Produto(sku="T2", slug="inativa", nome="Inativa", preco_centavos=100, ativo=False))
        db.session.commit()
    yield app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch):
    """Nada de chamadas externas nos testes: distância fixa de 8 km."""
    monkeypatch.setattr(frete, "distancia_km", lambda a, b: 8.0)


def _pid(app, sku="T1"):
    with app.app_context():
        return Produto.query.filter_by(sku=sku).first().id


def test_brl():
    assert formatar_brl(123456) == "R$ 1.234,56"
    assert formatar_brl(5) == "R$ 0,05"


def test_paginas_publicas(client):
    for url in ["/", "/catalogo", "/catalogo/fresas-de-topo", "/p/fresa-teste", "/carrinho", "/contato",
                "/info/sobre", "/info/trocas", "/conta/entrar", "/conta/cadastrar"]:
        assert client.get(url).status_code == 200, url


def test_produto_inativo_404(client):
    assert client.get("/p/inativa").status_code == 404


def test_filtros_catalogo(client):
    assert "Fresa Teste" in client.get("/catalogo?material=mdf&haste=6").get_data(as_text=True)
    assert "Fresa Teste" not in client.get("/catalogo?material=aluminio").get_data(as_text=True)
    assert "Fresa Teste" in client.get("/catalogo?q=6x22").get_data(as_text=True)


def test_admin_protegido(client):
    assert client.get("/admin/").status_code == 302
    assert client.post("/admin/produtos/importar").status_code == 302


def test_preco_por_quantidade(app):
    with app.app_context():
        p = Produto.query.filter_by(sku="T1").first()
        assert p.preco_para(1) == 5000
        assert p.preco_para(5) == 4500


def _comprar(client, app, qtd=1, entrega="local"):
    client.post("/carrinho/adicionar", data={"produto_id": _pid(app), "quantidade": qtd})
    return client.post("/finalizar", data={
        "nome": "Cliente Teste", "email": "cliente@teste.com", "telefone": "31988887777",
        "cep": "32115-190", "endereco": "Rua A", "numero": "10", "bairro": "Centro",
        "cidade": "Contagem", "uf": "MG", "entrega": entrega, "pagamento": "pix_manual",
    })


def test_checkout_pix_manual(client, app):
    r = _comprar(client, app, qtd=2)
    assert r.status_code == 302, r.get_data(as_text=True)
    with app.app_context():
        pedido = Pedido.query.one()
        # 2 x 50,00 = 100,00; 5% PIX = 5,00; entrega local base 15,00 (8 km, sem adicional)
        assert pedido.subtotal_centavos == 10000
        assert pedido.desconto_centavos == 500
        assert pedido.frete_centavos == 1500
        assert pedido.total_centavos == 11000
        assert Produto.query.filter_by(sku="T1").first().estoque == 8
        codigo, token = pedido.codigo, pedido.token_acesso
    pagina = client.get(f"/pedido/{codigo}?t={token}").get_data(as_text=True)
    assert "pix@cnc.test" in pagina
    # sem token, outra pessoa não vê o pedido
    assert app.test_client().get(f"/pedido/{codigo}").status_code == 404
    assert client.get("/carrinho").get_data(as_text=True).count("Seu carrinho está vazio") == 1


def test_frete_adulterado_rejeitado(client, app):
    r = _comprar(client, app, entrega="me:999")
    assert r.status_code == 200
    assert "opção de entrega válida" in r.get_data(as_text=True)


def test_retirada_sem_endereco(client, app):
    client.post("/carrinho/adicionar", data={"produto_id": _pid(app)})
    r = client.post("/finalizar", data={"nome": "Fulano Tal", "email": "f@t.com", "telefone": "31988887777",
                                        "cep": "32115190", "entrega": "retirada", "pagamento": "pix_manual"})
    assert r.status_code == 302


def test_estoque_insuficiente(client, app):
    r = _comprar(client, app, qtd=50)  # carrinho limita ao estoque (10)
    with app.app_context():
        assert Pedido.query.one().itens[0].quantidade == 10


def test_cancelar_devolve_estoque(client, app):
    _comprar(client, app, qtd=3)
    with app.app_context():
        from cnc.services import pedidos
        p = Pedido.query.one()
        pedidos.mudar_status(p, "cancelado")
        assert Produto.query.filter_by(sku="T1").first().estoque == 10


def test_cadastro_login_repetir(client, app):
    r = client.post("/conta/cadastrar", data={"email": "a@b.com", "senha": "12345678", "nome": "Ana Souza", "tipo": "pf"})
    assert r.status_code == 302
    _comprar(client, app)
    with app.app_context():
        codigo = Pedido.query.one().codigo
    client.post(f"/conta/pedidos/{codigo}/repetir")
    assert "Fresa Teste" in client.get("/carrinho").get_data(as_text=True)
    client.get("/conta/sair")
    assert client.post("/conta/entrar", data={"email": "a@b.com", "senha": "errada"}).status_code == 200
    assert client.post("/conta/entrar", data={"email": "a@b.com", "senha": "12345678"}).status_code == 302


def test_admin_fluxo(client, app):
    with app.app_context():
        u = Usuario(email="adm@cnc.test", nome="Admin", is_admin=True)
        u.set_senha("senha-forte-1")
        db.session.add(u)
        db.session.commit()
    client.post("/conta/entrar", data={"email": "adm@cnc.test", "senha": "senha-forte-1"})
    for url in ["/admin/", "/admin/produtos", "/admin/pedidos", "/admin/configuracoes", "/admin/produtos/novo",
                f"/admin/produtos/{_pid(app)}"]:
        assert client.get(url).status_code == 200, url
    r = client.post("/admin/produtos/novo", data={"nome": "V-bit 90 graus", "preco": "39,90", "ativo": "1",
                                                  "desenho": "vbit", "angulo": "90", "materiais": ["mdf"]})
    assert r.status_code == 302
    with app.app_context():
        p = Produto.query.filter_by(nome="V-bit 90 graus").one()
        assert p.preco_centavos == 3990 and p.sku.startswith("CNC-")
    assert client.get("/admin/produtos/exportar").status_code == 200


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class S3Falso:
    def __init__(self):
        self.objetos, self.apagados = {}, []

    def upload_fileobj(self, stream, bucket, chave, ExtraArgs):
        self.objetos[(bucket, chave)] = (stream.read(), ExtraArgs)

    def delete_object(self, Bucket, Key):
        self.apagados.append((Bucket, Key))

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objetos[(Bucket, Key)] = (Body, {"ContentType": ContentType})


def _admin_logado(client, app):
    with app.app_context():
        u = Usuario(email="adm@cnc.test", nome="Admin", is_admin=True)
        u.set_senha("senha-forte-1")
        db.session.add(u)
        db.session.commit()
    client.post("/conta/entrar", data={"email": "adm@cnc.test", "senha": "senha-forte-1"})


def _enviar_foto(client, pid, conteudo=PNG, nome="foto.png"):
    import io
    return client.post(f"/admin/produtos/{pid}", content_type="multipart/form-data", data={
        "nome": "Fresa Teste 6x22 mm haste 6 mm", "preco": "50", "ativo": "1", "desenho": "topo",
        "imagem": (io.BytesIO(conteudo), nome)})


def test_foto_vai_para_o_bucket(client, app, monkeypatch):
    from cnc.services import fotos
    s3 = S3Falso()
    monkeypatch.setattr(fotos, "_cliente", lambda: s3)
    app.config.update(S3_BUCKET="loja", S3_ENDPOINT="https://conta.r2.cloudflarestorage.com",
                      S3_ACCESS_KEY="k", S3_SECRET_KEY="s", S3_PUBLIC_URL="https://pub-x.r2.dev/")
    _admin_logado(client, app)
    pid = _pid(app)
    assert _enviar_foto(client, pid).status_code == 302
    with app.app_context():
        url1 = db.session.get(Produto, pid).imagem
    assert url1.startswith("https://pub-x.r2.dev/produtos/") and url1.endswith(".png")
    [((bucket, chave), (dados, extra))] = s3.objetos.items()
    assert bucket == "loja" and url1.endswith(chave) and dados == PNG and extra["ContentType"] == "image/png"
    # a página do produto mostra a foto do bucket
    with app.app_context():
        slug = db.session.get(Produto, pid).slug
    assert url1 in client.get(f"/p/{slug}").get_data(as_text=True)
    # trocar a foto apaga a antiga do bucket
    _enviar_foto(client, pid)
    assert s3.apagados == [("loja", url1.removeprefix("https://pub-x.r2.dev/"))]
    # arquivo que não é imagem é recusado e a foto atual fica
    _enviar_foto(client, pid, conteudo=b"<script>", nome="x.png")
    with app.app_context():
        assert db.session.get(Produto, pid).imagem.startswith("https://pub-x.r2.dev/produtos/")
    assert "Bucket externo" in client.get("/admin/configuracoes").get_data(as_text=True)


def test_foto_compartilhada_nao_e_apagada(client, app, monkeypatch):
    from cnc.services import fotos
    apagadas = []
    monkeypatch.setattr(fotos, "apagar", apagadas.append)
    _admin_logado(client, app)
    pid = _pid(app)
    with app.app_context():
        db.session.get(Produto, pid).imagem = "https://cdn.exemplo/comum.png"
        Produto.query.filter_by(sku="T2").one().imagem = "https://cdn.exemplo/comum.png"
        db.session.commit()
    _enviar_foto(client, pid)
    assert apagadas == []


def test_foto_sem_bucket_fica_no_disco(client, app):
    _admin_logado(client, app)
    pid = _pid(app)
    _enviar_foto(client, pid)
    with app.app_context():
        nome = db.session.get(Produto, pid).imagem
    assert not nome.startswith("http") and (Path(app.config["UPLOAD_DIR"]) / nome).read_bytes() == PNG
    assert client.get(f"/media/{nome}").status_code == 200


def test_importar_planilha_antiga(app):
    antiga = RAIZ / "produtos.xlsx"
    if not antiga.exists():
        pytest.skip("planilha antiga não encontrada")
    with app.app_context():
        r = planilha.importar(antiga)
        assert r["criados"] > 200
        p = Produto.query.filter_by(nome="Fresa Downcut 6x32 mm haste 6 mm").one()
        assert (p.diametro_mm, p.corte_mm, p.haste_mm) == (6, 32, 6)
        assert p.preco_centavos == 5800 and p.geometria == "downcut"
        b = Produto.query.filter_by(nome="Ballnose 1.5x6 mm Pinça 3.175").one()
        assert b.desenho == "ballnose" and b.haste_mm == 3.175
        # reimportar não duplica
        r2 = planilha.importar(antiga)
        assert r2["criados"] == 0
        assert r["atualizados"] == 0, "a planilha tem nomes repetidos"
        # a haste vem escrita do jeito certo no nome
        assert not [p.nome for p in Produto.query.all() if re.search(r"3\.1(7[6-9]|8\d)", p.nome)]


def test_preparo_automatico(tmp_path, monkeypatch):
    if not (RAIZ / "produtos.xlsx").exists():
        pytest.skip("planilha não encontrada")
    monkeypatch.setenv("ADMIN_EMAIL", "Dono@CNC.test")
    monkeypatch.setenv("ADMIN_SENHA", "senha-forte-123")

    class Cfg(TestConfig):
        AUTO_PREPARAR = True
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 'novo.db'}"
        UPLOAD_DIR = str(tmp_path / "uploads")

    app = create_app(Cfg)
    with app.app_context():
        total = Produto.query.count()
        assert total > 200
        u = Usuario.query.filter_by(email="dono@cnc.test").one()
        assert u.is_admin and u.verificar_senha("senha-forte-123")
        # fotos iniciais: produto do mapa recebe a foto; placeholder antigo e foto errada ficaram de fora
        rol = Produto.query.filter_by(nome="Rolamento para Fresa 12.7 mm").one()
        assert rol.imagem.startswith("inicial-") and (Path(Cfg.UPLOAD_DIR) / rol.imagem).exists()
        assert Produto.query.filter_by(nome="Esquadro Magnético 11KG").one().imagem is None
        assert Produto.query.filter(Produto.nome.like("Cinta Catraca%")).one().imagem is None
        com_foto = Produto.query.filter(Produto.imagem.isnot(None)).count()
        assert com_foto > 150
        rol.imagem = None  # o dono removeu a foto: não pode voltar sozinha
        db.session.commit()
    # reiniciar não duplica, não troca a senha nem refaz as fotos
    monkeypatch.setenv("ADMIN_SENHA", "outra-senha-456")
    app = create_app(Cfg)
    with app.app_context():
        assert Produto.query.count() == total
        assert Usuario.query.filter_by(email="dono@cnc.test").one().verificar_senha("senha-forte-123")
        assert Produto.query.filter_by(nome="Rolamento para Fresa 12.7 mm").one().imagem is None
        assert Produto.query.filter(Produto.imagem.isnot(None)).count() == com_foto - 1


def test_fotos_iniciais_nao_trocam_foto_existente(tmp_path):
    from cnc.services import preparo

    class Cfg(TestConfig):
        UPLOAD_DIR = str(tmp_path / "uploads")
    app = create_app(Cfg)
    with app.app_context():
        db.session.add_all([Produto(sku="A", slug="a", nome="Rolamento para Fresa 12.7 mm", preco_centavos=1,
                                    imagem="https://minha.foto/rolamento.png"),
                            Produto(sku="B", slug="b", nome="Rolamento para Fresa 9.5 mm", preco_centavos=1)])
        db.session.commit()
        preparo._fotos_iniciais()
        assert Produto.query.filter_by(sku="A").one().imagem == "https://minha.foto/rolamento.png"
        assert Produto.query.filter_by(sku="B").one().imagem.startswith("inicial-")


def test_fotos_iniciais_sobrevivem_ao_disco_apagado(tmp_path, monkeypatch):
    """Render sem disco permanente: o deploy apaga UPLOAD_DIR, mas a foto inicial é regravada,
    e vai para o bucket assim que ele for configurado."""
    import json
    from cnc.services import fotos, preparo
    arquivo = next(iter(json.loads((RAIZ / "fotos_iniciais" / "mapa.json").read_text(encoding="utf-8")).values()))

    class Cfg(TestConfig):
        UPLOAD_DIR = str(tmp_path / "uploads")
    app = create_app(Cfg)
    with app.app_context():
        db.session.add(Produto(sku="A", slug="a", nome="A", preco_centavos=1, imagem="inicial-" + arquivo))
        db.session.commit()
        preparo._reparar_fotos_iniciais()  # disco "apagado" pelo deploy: regrava
        assert (Path(Cfg.UPLOAD_DIR) / ("inicial-" + arquivo)).exists()

        s3 = S3Falso()
        monkeypatch.setattr(fotos, "_cliente", lambda: s3)
        app.config.update(S3_BUCKET="loja", S3_ENDPOINT="https://e", S3_ACCESS_KEY="k", S3_SECRET_KEY="s",
                          S3_PUBLIC_URL="https://pub-x.r2.dev")
        preparo._reparar_fotos_iniciais()  # bucket ativo: migra
        assert Produto.query.filter_by(sku="A").one().imagem == f"https://pub-x.r2.dev/produtos/inicial-{arquivo}"
        assert ("loja", f"produtos/inicial-{arquivo}") in s3.objetos


def test_raio_vira_diametro():
    d = planilha.inferir_do_nome("Ballnose Cônica 3D Raio 0,25 mm haste 6 mm")
    assert d["diametro_mm"] == 0.5 and d["haste_mm"] == 6


def test_webhook_aprova_pedido(client, app, monkeypatch):
    _comprar(client, app)
    with app.app_context():
        p = Pedido.query.one()
        codigo, total = p.codigo, p.total_centavos
    from cnc.services import pagamento
    monkeypatch.setattr(pagamento, "mp_ativo", lambda: True)
    monkeypatch.setattr(pagamento, "consultar", lambda pid: {
        "external_reference": codigo, "status": "approved", "transaction_amount": total / 100})
    r = client.post("/webhooks/mercadopago", json={"type": "payment", "data": {"id": "123"}})
    assert r.status_code == 200
    with app.app_context():
        assert Pedido.query.one().status == "pago"


def test_webhook_valor_errado_nao_aprova(client, app, monkeypatch):
    _comprar(client, app)
    with app.app_context():
        codigo = Pedido.query.one().codigo
    from cnc.services import pagamento
    monkeypatch.setattr(pagamento, "mp_ativo", lambda: True)
    monkeypatch.setattr(pagamento, "consultar", lambda pid: {
        "external_reference": codigo, "status": "approved", "transaction_amount": 0.01})
    client.post("/webhooks/mercadopago", json={"type": "payment", "data": {"id": "123"}})
    with app.app_context():
        assert Pedido.query.one().status == "aguardando_pagamento"


def _ids(opcoes):
    return {o.id: o for o in opcoes}


def test_entrega_local_pela_cidade_quando_sem_distancia(app, monkeypatch):
    monkeypatch.setattr(frete, "distancia_km", lambda a, b: None)
    cidades = {"30130010": ("Belo Horizonte", "MG"), "01310100": ("São Paulo", "SP"), "32115190": ("Contagem", "MG")}
    monkeypatch.setattr(frete, "consultar_cep", lambda cep: dict(
        zip(("cidade", "uf"), cidades[cep]), lat=None, lng=None))
    with app.app_context():
        bh = _ids(frete.calcular_opcoes("30130-010", 1000, 100))
        assert bh["local"].nome == "Entrega expressa (Belo Horizonte)" and bh["local"].valor == 1500
        assert "local" not in _ids(frete.calcular_opcoes("01310100", 1000, 100))
        assert _ids(frete.calcular_opcoes("30130010", 40000, 100))["local"].valor == 0  # acima do frete grátis


def test_fora_do_raio_nao_usa_lista_de_cidades(app, monkeypatch):
    monkeypatch.setattr(frete, "distancia_km", lambda a, b: 40.0)
    monkeypatch.setattr(frete, "cidade_atendida", lambda *a: "Belo Horizonte")
    with app.app_context():
        assert "local" not in _ids(frete.calcular_opcoes("30130010", 1000, 100))


def test_consulta_cep_usa_servico_reserva(app, monkeypatch):
    frete._info_cep.clear()
    respostas = {
        "awesomeapi": None,  # bloqueado
        "brasilapi": {"city": "Contagem", "state": "MG",
                      "location": {"coordinates": {"latitude": "-19.93", "longitude": "-44.05"}}},
    }
    monkeypatch.setattr(frete, "_get_json", lambda url: next(
        (v for k, v in respostas.items() if k in url), None))
    with app.app_context():
        info = frete.consultar_cep("32115190")
        assert (info["cidade"], info["uf"], info["lat"], info["lng"]) == ("Contagem", "MG", -19.93, -44.05)


def test_botao_testar_bucket(app, client, monkeypatch):
    from cnc.services import fotos
    _admin_logado(client, app)
    with app.app_context():
        p = Produto.query.first()
        p.imagem = "inicial-1489be6c4df3e9b1.webp"
        db.session.commit()
        pid = p.id
    app.config.update(S3_BUCKET="loja", S3_ENDPOINT="https://conta.r2.cloudflarestorage.com",
                      S3_ACCESS_KEY="k", S3_SECRET_KEY="s", S3_PUBLIC_URL="https://pub-x.r2.dev")

    class Recusa(S3Falso):
        def put_object(self, **kw):
            raise RuntimeError("AccessDenied")
    monkeypatch.setattr(fotos, "_cliente", lambda: Recusa())
    r = client.post("/admin/configuracoes/testar-bucket", follow_redirects=True)
    assert "AccessDenied" in r.get_data(as_text=True)

    s3 = S3Falso()
    monkeypatch.setattr(fotos, "_cliente", lambda: s3)
    r = client.post("/admin/configuracoes/testar-bucket", follow_redirects=True)
    assert "1 fotos iniciais enviadas" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Produto, pid).imagem == "https://pub-x.r2.dev/produtos/inicial-1489be6c4df3e9b1.webp"
