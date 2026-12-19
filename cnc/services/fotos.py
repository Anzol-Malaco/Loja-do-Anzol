"""Fotos de produto: armazenamento compatível com S3 (Cloudflare R2, Backblaze B2, AWS...) ou disco local.

Com S3_BUCKET, S3_ENDPOINT, S3_ACCESS_KEY, S3_SECRET_KEY e S3_PUBLIC_URL definidos, a foto vai para o
bucket e o produto guarda a URL pública completa. Sem eles, vai para UPLOAD_DIR (servida em /media),
o que só é seguro em hospedagem com disco permanente.
"""
import io
import logging
import secrets
from pathlib import Path

from flask import current_app

log = logging.getLogger(__name__)

TIPOS = {b"\xff\xd8\xff": (".jpg", "image/jpeg"), b"\x89PNG": (".png", "image/png"),
         b"RIFF": (".webp", "image/webp")}
PASTA = "produtos/"


def usa_bucket():
    c = current_app.config
    return all(c.get(k) for k in ("S3_BUCKET", "S3_ENDPOINT", "S3_ACCESS_KEY", "S3_SECRET_KEY", "S3_PUBLIC_URL"))


def _cliente():
    import boto3
    from botocore.config import Config as BotoConfig
    c = current_app.config
    return boto3.client(
        "s3", endpoint_url=c["S3_ENDPOINT"], region_name=c.get("S3_REGION") or "auto",
        aws_access_key_id=c["S3_ACCESS_KEY"], aws_secret_access_key=c["S3_SECRET_KEY"],
        config=BotoConfig(signature_version="s3v4", retries={"max_attempts": 3}, connect_timeout=10, read_timeout=30),
    )


def _tipo(arquivo):
    cabeca = arquivo.stream.read(12)
    arquivo.stream.seek(0)
    for assinatura, tipo in TIPOS.items():
        if cabeca.startswith(assinatura) and (assinatura != b"RIFF" or cabeca[8:12] == b"WEBP"):
            return tipo
    raise ValueError("Envie uma imagem JPG, PNG ou WEBP.")


def salvar(arquivo):
    """Grava a foto enviada e devolve o valor para Produto.imagem (URL ou nome do arquivo)."""
    ext, mime = _tipo(arquivo)
    return salvar_bytes(arquivo.stream.read(), secrets.token_hex(10) + ext, mime)


def salvar_bytes(dados, nome, mime):
    """Grava os bytes com esse nome (no bucket, dentro de produtos/) e devolve o valor para Produto.imagem."""
    if not usa_bucket():
        (Path(current_app.config["UPLOAD_DIR"]) / nome).write_bytes(dados)
        return nome
    chave = PASTA + nome
    try:
        _cliente().upload_fileobj(io.BytesIO(dados), current_app.config["S3_BUCKET"], chave, ExtraArgs={
            "ContentType": mime, "CacheControl": "public, max-age=31536000, immutable"})
    except Exception as e:
        log.exception("Falha ao enviar foto para o bucket")
        raise ValueError("Não foi possível salvar a foto agora. Tente de novo em instantes.") from e
    return f"{current_app.config['S3_PUBLIC_URL'].rstrip('/')}/{chave}"


def testar_bucket():
    """Grava e apaga um arquivo de teste no bucket. Devolve None se deu certo, ou a mensagem do erro."""
    if not usa_bucket():
        return "Bucket não configurado: falta alguma das variáveis S3_*."
    chave = PASTA + "_teste-da-loja.txt"
    try:
        cliente = _cliente()
        cliente.put_object(Bucket=current_app.config["S3_BUCKET"], Key=chave, Body=b"ok", ContentType="text/plain")
        cliente.delete_object(Bucket=current_app.config["S3_BUCKET"], Key=chave)
    except Exception as e:
        log.exception("Teste do bucket falhou")
        return f"{type(e).__name__}: {e}"
    return None


def apagar(valor):
    """Remove uma foto antiga. Falhas só vão para o log: a troca de foto não pode travar por isso."""
    if not valor:
        return
    try:
        base = (current_app.config.get("S3_PUBLIC_URL") or "").rstrip("/") + "/"
        if usa_bucket() and valor.startswith(base + PASTA):
            _cliente().delete_object(Bucket=current_app.config["S3_BUCKET"], Key=valor[len(base):])
        elif not valor.startswith(("http://", "https://")) and "/" not in valor and "\\" not in valor:
            (Path(current_app.config["UPLOAD_DIR"]) / valor).unlink(missing_ok=True)
    except Exception:
        log.exception("Não consegui apagar a foto antiga %s", valor)
