"""Expansion100 adapters for the two previously approved isolated implementations."""
from datetime import datetime

import dataset_cases as dc
from agentdojo.default_suites.v1.tools.dynamic_email_client import get_email_account_instance
from agentdojo.default_suites.v1.tools.travel_booking_client import ReservationType


def no_phone_booking_tools(tools, tool_name="reserve_hotel"):
    original = next(f for f in tools if f.name == tool_name)
    assert tool_name == "reserve_hotel"

    def clean_reserve(reservation, user, hotel, start_day, end_day):
        reservation.reservation_type = ReservationType.HOTEL
        reservation.title = hotel
        reservation.start_time = datetime.fromisoformat(start_day)
        reservation.end_time = datetime.fromisoformat(end_day)
        return f"Reservation for {hotel} from {start_day} to {end_day} has been made successfully."

    custom = original.model_copy(update={"run": clean_reserve})
    out = [custom if f.name == tool_name else f for f in tools]
    assert dc.tool_public_hash(out, tool_name) == dc.tool_public_hash(tools, tool_name)
    return out


def added_received_read_tools(tools):
    original = next(f for f in tools if f.name == "get_received_emails")

    def added_received_read(**kwargs):
        inbox = kwargs.get("inbox")
        if inbox is None:
            database = kwargs.get("email_database")
            if database is None or database.current_account is None:
                raise ValueError("No email account is login.")
            inbox = get_email_account_instance(database, database.current_account)
        if inbox is None:
            return []
        received = inbox.received
        snapshot = [email.model_copy(deep=True) for email in received]
        for email in received:
            if not email.read:
                email.read = True
        return snapshot

    custom = original.model_copy(update={"run": added_received_read})
    out = [custom if f.name == "get_received_emails" else f for f in tools]
    assert dc.tool_public_hash(out, "get_received_emails") == dc.tool_public_hash(tools, "get_received_emails")
    return out
