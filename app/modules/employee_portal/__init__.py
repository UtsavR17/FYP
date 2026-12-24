from flask import Blueprint

bp = Blueprint('employee_portal', __name__)

from app.modules.employee_portal import routes, sales_routes  # noqa: E402, F401
