from flask import Blueprint

bp = Blueprint('reservation_application', __name__)

from app.modules.reservation_application import routes  # noqa: E402,F401
