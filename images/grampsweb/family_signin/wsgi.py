"""What gunicorn runs: Gramps Web with family sign-in attached."""

from gramps_webapi.wsgi import app

from .api import init_app

init_app(app)
