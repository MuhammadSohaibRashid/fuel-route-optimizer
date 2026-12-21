from django.db import models


class FuelStation(models.Model):
    """A truck stop from the supplied fuel-price file, geocoded once at import."""

    opis_id = models.PositiveIntegerField(unique=True, help_text="OPIS Truckstop ID")
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=128)
    state = models.CharField(max_length=2, db_index=True)
    rack_id = models.PositiveIntegerField(null=True, blank=True)
    retail_price = models.DecimalField(max_digits=7, decimal_places=4, help_text="USD per gallon")
    latitude = models.FloatField()
    longitude = models.FloatField()
    geocode_source = models.CharField(
        max_length=32,
        default="city_centroid",
        help_text="How the coordinates were derived (city centroid, alias, manual).",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["state", "city", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) ${self.retail_price}"
