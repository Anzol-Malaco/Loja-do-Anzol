# Compatibilidade: permite iniciar com "gunicorn app:app" (comando antigo do Render).
# O ponto de entrada oficial é wsgi.py.
from wsgi import app  # noqa: F401
