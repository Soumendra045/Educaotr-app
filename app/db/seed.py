import logging

from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.common import States

logger = logging.getLogger(__name__)

# All 28 Indian states and 8 Union Territories
INDIA_STATES_AND_UTS: list[tuple[str, str]] = [
    ("Andhra Pradesh", "AP"),
    ("Arunachal Pradesh", "AR"),
    ("Assam", "AS"),
    ("Bihar", "BR"),
    ("Chhattisgarh", "CG"),
    ("Goa", "GA"),
    ("Gujarat", "GJ"),
    ("Haryana", "HR"),
    ("Himachal Pradesh", "HP"),
    ("Jharkhand", "JH"),
    ("Karnataka", "KA"),
    ("Kerala", "KL"),
    ("Madhya Pradesh", "MP"),
    ("Maharashtra", "MH"),
    ("Manipur", "MN"),
    ("Meghalaya", "ML"),
    ("Mizoram", "MZ"),
    ("Nagaland", "NL"),
    ("Odisha", "OD"),
    ("Punjab", "PB"),
    ("Rajasthan", "RJ"),
    ("Sikkim", "SK"),
    ("Tamil Nadu", "TN"),
    ("Telangana", "TS"),
    ("Tripura", "TR"),
    ("Uttar Pradesh", "UP"),
    ("Uttarakhand", "UK"),
    ("West Bengal", "WB"),
    ("Andaman and Nicobar Islands", "AN"),
    ("Chandigarh", "CH"),
    ("Dadra and Nagar Haveli and Daman and Diu", "DN"),
    ("Delhi", "DL"),
    ("Jammu and Kashmir", "JK"),
    ("Ladakh", "LA"),
    ("Lakshadweep", "LD"),
    ("Puducherry", "PY"),
]


async def seed_states() -> int:
    """Idempotently insert missing Indian states and Union Territories."""
    async with AsyncSessionLocal() as session:
        existing_rows = (await session.execute(select(States.state_name, States.state_code))).all()
        existing_names = {row[0].strip().lower() for row in existing_rows}
        existing_codes = {row[1].strip().upper() for row in existing_rows}

        to_add = [
            States(state_name=name, state_code=code)
            for name, code in INDIA_STATES_AND_UTS
            if name.lower() not in existing_names and code.upper() not in existing_codes
        ]
        if to_add:
            session.add_all(to_add)
            await session.commit()
            logger.info("Seeded %d states/UTs into `states` table.", len(to_add))
        return len(to_add)
