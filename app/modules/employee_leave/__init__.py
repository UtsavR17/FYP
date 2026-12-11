from flask import Blueprint

bp = Blueprint('employee_leave', __name__)

from app.modules.employee_leave import routes  # noqa: E402, F401
