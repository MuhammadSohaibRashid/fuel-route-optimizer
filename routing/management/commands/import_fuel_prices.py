"""Load the fuel-price CSV into the database, geocoding each truck stop offline.

    python manage.py import_fuel_prices            # uses the bundled CSV
    python manage.py import_fuel_prices --csv path/to/file.csv

* Non-US rows (Canadian provinces) are skipped: the API is USA-only.
* The same OPIS ID can appear several times (brand-name variants); the lowest
  retail price is kept.
* Coordinates come from the bundled US-cities table, so no API calls are made.
"""

import csv
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from routing.models import FuelStation
from routing.services.gazetteer import US_STATE_CODES, get_gazetteer
from routing.services.station_index import reset_index


class Command(BaseCommand):
    help = "Import fuel prices CSV and geocode stations (offline)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--csv",
            default=str(settings.FUEL_ROUTE["DATA_DIR"] / "fuel-prices-for-be-assessment.csv"),
        )

    def handle(self, *args, **opts):
        gaz = get_gazetteer()
        best: dict[int, dict] = {}
        skipped_country = unmatched = rows_read = 0
        unmatched_places = set()

        with open(opts["csv"], newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                rows_read += 1
                state = row["State"].strip().upper()
                if state not in US_STATE_CODES:
                    skipped_country += 1
                    continue
                price = Decimal(row["Retail Price"].strip())
                opis_id = int(row["OPIS Truckstop ID"])
                if opis_id in best and best[opis_id]["retail_price"] <= price:
                    continue
                found = gaz.find(row["City"], state)
                if not found:
                    unmatched += 1
                    unmatched_places.add(f'{row["City"].strip()}, {state}')
                    continue
                lat, lon, source = found
                best[opis_id] = {
                    "opis_id": opis_id,
                    "name": row["Truckstop Name"].strip(),
                    "address": row["Address"].strip(),
                    "city": row["City"].strip(),
                    "state": state,
                    "rack_id": int(row["Rack ID"]) if row["Rack ID"].strip() else None,
                    "retail_price": price.quantize(Decimal("0.0001")),
                    "latitude": lat,
                    "longitude": lon,
                    "geocode_source": source,
                }

        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create([FuelStation(**v) for v in best.values()], batch_size=1000)
        reset_index()

        self.stdout.write(self.style.SUCCESS(
            f"Read {rows_read} rows -> imported {len(best)} unique US stations "
            f"(skipped {skipped_country} non-US rows, {unmatched} rows not geocoded)."
        ))
        if unmatched_places:
            self.stdout.write("Not geocoded: " + "; ".join(sorted(unmatched_places)))
