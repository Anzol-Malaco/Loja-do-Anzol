import getpass

import click

from .extensions import db
from .models import Usuario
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

    @app.cli.command("categorias")
    def categorias():
        """Cria as categorias padrão."""
        planilha.garantir_categorias()
        click.echo("Categorias criadas.")
