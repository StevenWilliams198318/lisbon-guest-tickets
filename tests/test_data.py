"""Loader tests that need no real data: BOM handling and clear errors for the wrong file."""

from __future__ import annotations

import pytest

from lisbon_tickets.data import CsvFormatError, load_listings, load_tickets

TICKET_HEADER = (
    "ticket_id,opened_at,reservation_id,guest_name,guest_language,original_listing_id,original_listing_title,"
    "neighborhood,property_type,bedrooms,party_size,check_in_date,check_out_date,nightly_price,total_paid,host_id,"
    "host_cancelled_at,host_last_reply_at,guest_requested,guest_message,expected_outcome"
)
TICKET_ROW = (
    "LIS-TKT-0001,2026-11-16T13:42:00Z,RES-1,A Guest,en,LST-200001,Studio,Alfama,Entire studio,0,2,"
    "2026-11-16,2026-11-19,92.00,276.00,HOST-1,2026-11-16T08:12:00Z,,rebooking,\"Booking cancelled, help.\",rebooking"
)
LISTING_HEADER = "listing_id,host_id,neighborhood,bedrooms,max_guests,title,nightly_price,available_from,available_to,status,instant_book,rating"
LISTING_ROW = "LST-100004,HOST-4002,Belem,1,2,Bright 1BR flat in Belem,87.05,2026-11-16,2026-11-21,available,False,"


def test_tickets_with_bom_load(tmp_path):
    p = tmp_path / "tickets.csv"
    p.write_bytes(("\ufeff" + TICKET_HEADER + "\r\n" + TICKET_ROW + "\r\n").encode("utf-8"))
    tickets = load_tickets(p)
    assert list(tickets) == ["LIS-TKT-0001"]
    assert not hasattr(tickets["LIS-TKT-0001"], "expected_outcome")


def test_listings_with_bom_load(tmp_path):
    p = tmp_path / "listings.csv"
    p.write_bytes(("\ufeff" + LISTING_HEADER + "\r\n" + LISTING_ROW + "\r\n").encode("utf-8"))
    assert load_listings(p)["LST-100004"].rating is None


def test_listings_file_under_tickets_name_gives_clear_error(tmp_path):
    p = tmp_path / "tickets.csv"
    p.write_text(LISTING_HEADER + "\n" + LISTING_ROW + "\n", encoding="utf-8")
    with pytest.raises(CsvFormatError, match="open listings file saved under the tickets name"):
        load_tickets(p)


def test_missing_file_says_where_to_put_it(tmp_path):
    with pytest.raises(FileNotFoundError, match="data/"):
        load_tickets(tmp_path / "nope.csv")
