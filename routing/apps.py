import os
import sys
import threading

from django.apps import AppConfig


class RoutingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "routing"

    def ready(self):
        """Pre-load the city table and station index in the background so the
        first API request is as fast as the rest (~0.8 s of one-off work)."""
        if os.environ.get("FUEL_ROUTE_WARMUP", "1") != "1":
            return
        argv = sys.argv
        if argv and argv[0].endswith("manage.py") and (len(argv) < 2 or argv[1] != "runserver"):
            return  # migrate / test / import commands: nothing to warm
        threading.Thread(target=_warm_up, name="fuel-route-warmup", daemon=True).start()


def _warm_up():
    from django.db import DatabaseError

    from .services.gazetteer import get_gazetteer
    from .services.station_index import get_index, reset_index

    get_gazetteer()
    try:
        get_index()
    except DatabaseError:  # tables not migrated yet
        reset_index()
