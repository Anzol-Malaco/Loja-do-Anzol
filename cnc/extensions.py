from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

db = SQLAlchemy()
csrf = CSRFProtect()
login_manager = LoginManager()
login_manager.login_view = "conta.entrar"
login_manager.login_message = "Entre na sua conta para continuar."
limiter = Limiter(key_func=get_remote_address, default_limits=["600 per hour"])
