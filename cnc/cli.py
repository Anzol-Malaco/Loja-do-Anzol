import getpass
import re

import click

from .extensions import db
from .models import Produto, Usuario
from .services import planilha


def registrar(app):
    @app.cli.command("importar")
    @click.argument("arquivo", type=click.Path(exists=True))
    def importar(arquivo):
        """Importa produtos de uma planilha .xlsx (formato novo ou antigo)."""
        r = planilha.importar(arquivo)
        click.echo(f"Criados: {r['criados']}  Atualizados: {r['atualizados']}  Ignorados: {r['ignorados']}")
        for e in r["erros"]:
            click.echo(f"  {e}")

    @app.cli.command("criar-admin")
    @click.argument("email")
    @click.option("--nome", default="Administrador")
    def criar_admin(email, nome):
        """Cria (ou promove) um usuário administrador."""
        u = Usuario.query.filter_by(email=email.lower()).first()
        if u is None:
            senha = getpass.getpass("Senha: ")
            if len(senha) < 8:
                raise click.ClickException("Use pelo menos 8 caracteres.")
            u = Usuario(email=email.lower(), nome=nome)
            u.set_senha(senha)
            db.session.add(u)
        u.is_admin = True
        db.session.commit()
        click.echo(f"{email} agora é administrador.")

    @app.cli.command("corrigir-catalogo")
    @click.option("--aplicar", is_flag=True, help="Grava as correções (sem isto, só mostra).")
    def corrigir_catalogo(aplicar):
        """Corrige hastes "3.176…3.181" no nome e o diâmetro das fresas com "Raio" no nome."""
        erro_haste = re.compile(r"(Pin[çc]a\s*)3\.1(7[6-9]|8\d)\b")
        mudancas = 0
        for p in Produto.query.order_by(Produto.sku).all():
            novo = erro_haste.sub(r"\g<1>3.175", p.nome)
            if novo != p.nome:
                if Produto.query.filter(Produto.nome == novo, Produto.id != p.id).first():
                    click.echo(f"  ATENÇÃO {p.sku}: já existe '{novo}'. Desative um dos dois no painel.")
                else:
                    click.echo(f"  {p.sku}: '{p.nome}' -> '{novo}'")
                    p.nome, p.slug = novo, planilha._slug_unico(novo, p.id)
                    mudancas += 1
            if re.search(r"\braio\b", p.nome, re.I):
                d = planilha.inferir_do_nome(p.nome).get("diametro_mm")
                if d is not None and d != p.diametro_mm:
                    click.echo(f"  {p.sku}: diâmetro {p.diametro_mm} -> {d}  ({p.nome})")
                    p.diametro_mm = d
                    mudancas += 1
        if not mudancas:
            click.echo("Nada a corrigir.")
        elif aplicar:
            db.session.commit()
            click.echo(f"{mudancas} correções gravadas.")
        else:
            db.session.rollback()
            click.echo(f"{mudancas} correções encontradas. Rode de novo com --aplicar para gravar.")

    @app.cli.command("categorias")
    def categorias():
        """Cria as categorias padrão."""
        planilha.garantir_categorias()
        click.echo("Categorias criadas.")
