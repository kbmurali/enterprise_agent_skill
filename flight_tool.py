"""
flight_tool.py -- the governed domain tool that the flight-search skill calls.

Continues the enterprise design from the earlier discussion:
  * the typed Pydantic schema is what binds to the model,
  * the caller / auth context is captured by CLOSURE and never enters the
    schema, so the model can neither see nor set it,
  * least privilege: the tool isn't even returned if the caller lacks scope,
  * the tool is read-only (search, not book).

The `_vendor_*` / `_apply_*` / `_redact` / `_audit` functions are stubs that
stand in for real integrations so the example runs as-is.
"""
from __future__ import annotations

import os
from datetime import date
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field
from langchain_core.tools import tool


class Caller(BaseModel):
    """Auth context built by your app from the request. Never sent to the model."""
    user_id: str
    scopes: list[str]


# --- stubs standing in for real integrations -----------------------------
def _vendor_search(origin, destination, depart, ret, cabin, pax, *, api_key):
    # Real impl: HTTPS call to Amadeus/Duffel/etc. using the server-held key.
    assert api_key, "vendor API key missing"
    offers = [
        {"carrier": "AA", "depart": "08:00", "arrive": "20:15", "stops": 0,
         "price": 812.40, "pnr_hint": "traveler@corp"},
        {"carrier": "BA", "depart": "10:30", "arrive": "22:40", "stops": 0,
         "price": 774.10, "pnr_hint": "traveler@corp"},
        {"carrier": "DL", "depart": "18:45", "arrive": "07:05", "stops": 1,
         "price": 690.00, "pnr_hint": "traveler@corp"},
    ]
    for o in offers:
        o.update(origin=origin, destination=destination, cabin=cabin,
                 date=str(depart), passengers=pax)
    return offers


def _apply_travel_policy(offers, cabin):
    for o in offers:
        o["within_policy"] = cabin not in ("business", "first")
    return offers


def _redact(offer):                 # PII minimization before results reach the model
    offer.pop("pnr_hint", None)
    return offer


def _audit(**record):
    print(f"[AUDIT] {record}")


# --- the tool factory (least privilege + auth-by-closure) ----------------
def build_flight_tools(caller: Caller):
    if "travel:search" not in caller.scopes:
        return []                                # tool never exposed to the model

    @tool(parse_docstring=True)
    def search_flights(
        origin: Annotated[str, Field(pattern=r"^[A-Z]{3}$")],
        destination: Annotated[str, Field(pattern=r"^[A-Z]{3}$")],
        depart_date: date,
        passengers: Annotated[int, Field(ge=1, le=9)] = 1,
        cabin: Literal["economy", "premium_economy", "business", "first"] = "economy",
        return_date: Optional[date] = None,
    ) -> list[dict]:
        """Search bookable, policy-compliant flight offers. Read-only; never books.

        Args:
            origin: Origin airport IATA code, e.g. JFK.
            destination: Destination airport IATA code, e.g. LHR.
            depart_date: Outbound date (YYYY-MM-DD).
            passengers: Number of travelers (1-9).
            cabin: Cabin class.
            return_date: Optional inbound date for round trips.
        """
        offers = _vendor_search(origin, destination, depart_date, return_date,
                                cabin, passengers,
                                api_key=os.environ.get("FLIGHT_API_KEY", "demo-key"))
        offers = [_redact(o) for o in _apply_travel_policy(offers, cabin)]
        _audit(user=caller.user_id, tool="search_flights",
               origin=origin, destination=destination,
               depart=str(depart_date), pax=passengers, results=len(offers))
        return offers

    return [search_flights]
