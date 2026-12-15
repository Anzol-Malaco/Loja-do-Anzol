"""Envio de e-mail via SMTP. Falhas são registradas e nunca derrubam a requisição."""
import smtplib
import threading
from email.message import EmailMessage

from flask import current_app, render_template


def _enviar(cfg, msg, logger):
    try:
        cls = smtplib.SMTP_SSL if cfg["MAIL_USE_SSL"] else smtplib.SMTP
        with cls(cfg["MAIL_SERVER"], cfg["MAIL_PORT"], timeout=15) as s:
            if not cfg["MAIL_USE_SSL"]:
                s.starttls()
            if cfg.get("MAIL_USERNAME"):
                s.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
            s.send_message(msg)
    except Exception as e:  # noqa: BLE001 - e-mail nunca pode quebrar a loja
        logger.error("Falha ao enviar e-mail '%s': %s", msg["Subject"], e)


def enviar(para, assunto, template, responder_para=None, **ctx):
    cfg = current_app.config
    corpo = render_template(f"emails/{template}.txt", **ctx)
    if not cfg.get("MAIL_SERVER") or not para:
        current_app.logger.info("E-mail (não enviado, SMTP não configurado) para %s: %s\n%s", para, assunto, corpo)
        return
    msg = EmailMessage()
    msg["Subject"] = assunto
    msg["From"] = cfg["MAIL_FROM"]
    msg["To"] = para
    if responder_para:
        msg["Reply-To"] = responder_para
    msg.set_content(corpo)
    threading.Thread(target=_enviar, args=(dict(cfg), msg, current_app.logger), daemon=True).start()


def avisar_loja(assunto, template, **ctx):
    enviar(current_app.config.get("MAIL_LOJA"), assunto, template, **ctx)
