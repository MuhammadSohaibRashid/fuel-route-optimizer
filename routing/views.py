from urllib.parse import urlencode

from django.shortcuts import render
from django.urls import reverse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import RouteRequestSerializer
from .services.geocoding import GeocodingError
from .services.optimizer import InfeasibleRouteError
from .services.planner import build_plan
from .services.routing_client import RoutingError
from .services.station_index import get_index


def _run(params):
    """Validate input and build the plan.

    Returns (plan, None, data) on success or (None, (status, body), data) on error.
    """
    serializer = RouteRequestSerializer(data=params)
    if not serializer.is_valid():
        return None, (status.HTTP_400_BAD_REQUEST, {"errors": serializer.errors}), None
    data = serializer.validated_data
    try:
        plan = build_plan(
            data["start"], data["finish"],
            max_detour_miles=data.get("max_detour_miles"),
            start_fuel_percent=data["start_fuel_percent"],
            stop_penalty_usd=data.get("stop_penalty_usd"),
            include_geometry=data["include_geometry"],
        )
    except GeocodingError as exc:
        return None, (status.HTTP_400_BAD_REQUEST, {"error": str(exc)}), data
    except InfeasibleRouteError as exc:
        return None, (status.HTTP_422_UNPROCESSABLE_ENTITY, {"error": str(exc)}), data
    except RoutingError as exc:
        return None, (status.HTTP_502_BAD_GATEWAY, {"error": str(exc)}), data
    return plan, None, data


class RoutePlanView(APIView):
    """Plan the cheapest fuel stops between two US locations.

    GET  /api/v1/route/?start=New York, NY&finish=Los Angeles, CA
    POST /api/v1/route/  {"start": "...", "finish": "..."}
    """

    def get(self, request):
        return self._handle(request, request.query_params)

    def post(self, request):
        return self._handle(request, request.data)

    def _handle(self, request, params):
        plan, error, data = _run(params)
        if error:
            return Response(error[1], status=error[0])
        map_params = {"start": data["start"], "finish": data["finish"],
                      "start_fuel_percent": data["start_fuel_percent"]}
        for optional in ("max_detour_miles", "stop_penalty_usd"):
            if data.get(optional) is not None:
                map_params[optional] = data[optional]
        plan["map_url"] = request.build_absolute_uri(reverse("route-map")) + "?" + urlencode(map_params)
        return Response(plan)


class RouteMapView(APIView):
    """Interactive Leaflet map of the same plan (re-uses the cached route: no extra API call)."""

    def get(self, request):
        params = request.query_params.copy()
        params["include_geometry"] = "true"
        plan, error, _ = _run(params)
        if error:
            return render(request, "routing/error.html", {"error": error[1]}, status=error[0])
        return render(request, "routing/map.html", {"plan": plan})


class HealthView(APIView):
    def get(self, request):
        return Response({"status": "ok", "stations_loaded": len(get_index())})
