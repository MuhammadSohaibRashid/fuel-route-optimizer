from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        max_length=200, help_text="Start location in the USA: 'City, ST', 'City, State' or 'lat,lon'."
    )
    finish = serializers.CharField(max_length=200, help_text="Finish location in the USA.")
    max_detour_miles = serializers.FloatField(
        required=False, min_value=1, max_value=50,
        help_text="How far off the route a station may be (default 10).",
    )
    start_fuel_percent = serializers.FloatField(
        required=False, default=0, min_value=0, max_value=100,
        help_text="Tank level at departure. 0 (default) = every mile of the trip is paid for.",
    )
    stop_penalty_usd = serializers.FloatField(
        required=False, min_value=0, max_value=500,
        help_text="A stop must save at least this many dollars to be planned (default 10). "
                  "0 = absolute cheapest plan, even if it means many small top-ups.",
    )
    include_geometry = serializers.BooleanField(
        required=False, default=True, help_text="Include the route GeoJSON line in the response."
    )
