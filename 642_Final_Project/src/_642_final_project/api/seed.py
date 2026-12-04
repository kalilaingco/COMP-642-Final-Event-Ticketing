"""Sample data copied from 02_seed.sql, used by the in-memory repository."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from .schemas import Event, TicketType, User, Venue

USERS = [
    User(user_id=i, email=e, full_name=n, role=r)
    for i, (e, n, r) in enumerate(
        [
            ("alice.romero@tickets.com", "Alice Romero", "admin"),
            ("ben.okafor@tickets.com", "Ben Okafor", "admin"),
            ("carla.nguyen@gmail.com", "Carla Nguyen", "customer"),
            ("dev.patel@gmail.com", "Dev Patel", "customer"),
            ("emma.j@yahoo.com", "Emma Johansson", "customer"),
            ("felix.moreno@gmail.com", "Felix Moreno", "customer"),
            ("grace.kim@outlook.com", "Grace Kim", "customer"),
            ("hiro.tanaka@gmail.com", "Hiro Tanaka", "customer"),
            ("isla.brooks@yahoo.com", "Isla Brooks", "customer"),
            ("jamal.wright@gmail.com", "Jamal Wright", "customer"),
            ("kenji.sato@outlook.com", "Kenji Sato", "customer"),
            ("lena.fischer@gmail.com", "Lena Fischer", "customer"),
            ("admin@tickets.com", "ADMIN", "admin"),  # the GUI's ADMIN entry
        ],
        start=1,
    )
]

VENUES = [
    Venue(venue_id=i, name=n, address=a, city=c, capacity=cap)
    for i, (n, a, c, cap) in enumerate(
        [
            ("Crypto.com Arena", "1111 S Figueroa St", "Los Angeles", 20000),
            ("Kia Forum", "3900 W Manchester Blvd", "Inglewood", 17500),
            ("Hollywood Bowl", "2301 N Highland Ave", "Los Angeles", 17500),
            ("Los Angeles Convention Center", "1201 S Figueroa St", "Los Angeles", 20000),
            ("Intuit Dome", "3930 W Century Blvd", "Inglewood", 18000),
        ],
        start=1,
    )
]

_EVENTS = [
    (1, "Drake", "concert", "2026-12-12 20:00", "2026-12-12 23:30", "scheduled"),
    (4, "AI and Data Science Conference", "conference", "2027-01-20 09:00", "2027-01-21 18:00", "scheduled"),
    (5, "Clippers vs Lakers", "sports", "2026-12-05 19:30", "2026-12-05 22:00", "scheduled"),
    (2, "SZA", "concert", "2027-01-15 19:30", "2027-01-15 23:00", "scheduled"),
    (3, "Tame Impala", "concert", "2027-02-06 19:00", "2027-02-06 22:30", "scheduled"),
    (1, "Doja Cat", "concert", "2026-12-18 20:00", "2026-12-18 23:00", "scheduled"),
    (2, "Ariana Grande", "concert", "2026-12-19 19:30", "2026-12-19 23:00", "scheduled"),
    (1, "Post Malone", "concert", "2026-09-20 19:00", "2026-09-20 23:00", "completed"),
]


def events(venues: dict[int, Venue]) -> list[Event]:
    fmt = "%Y-%m-%d %H:%M"
    return [
        Event(
            event_id=i,
            venue_id=v,
            venue_name=venues[v].name,
            title=t,
            category=c,
            start_time=datetime.strptime(s, fmt),
            end_time=datetime.strptime(e, fmt),
            status=st,
        )
        for i, (v, t, c, s, e, st) in enumerate(_EVENTS, start=1)
    ]


TICKET_TYPES = [
    TicketType(
        ticket_type_id=i, event_id=ev, name=n, price=Decimal(p), quantity_total=tot, quantity_sold=sold
    )
    for i, (ev, n, p, tot, sold) in enumerate(
        [
            (1, "General", "150.00", 300, 12),
            (1, "VIP", "450.00", 50, 4),
            (2, "Early Bird", "199.00", 200, 3),
            (2, "Standard", "299.00", 400, 4),
            (2, "Student", "99.00", 100, 11),
            (3, "Upper Level", "90.00", 1200, 40),
            (3, "Courtside", "1200.00", 40, 6),
            (4, "General", "120.00", 300, 2),
            (4, "VIP", "350.00", 40, 2),
            (5, "Lawn", "65.00", 300, 5),
            (5, "Box Seat", "180.00", 100, 2),
            (6, "Meet & Greet", "400.00", 25, 24),
            (7, "General", "130.00", 500, 15),
            (8, "General", "95.00", 300, 25),
            (8, "VIP", "300.00", 30, 3),
            (6, "General", "110.00", 400, 2),
            (7, "VIP", "400.00", 50, 2),
        ],
        start=1,
    )
]
