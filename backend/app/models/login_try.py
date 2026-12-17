"""Failed logins from one client's address (audit N6, h01.7; backlog 4.1.4): a row per try
not yet given back, so every copy of the web service counts the same tries and a restart
forgets none (app/core/login_limit.py). The address is kept only as a keyed hash; the
table has no workspace and only the system scope reads or writes it (migration 0059).
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, LargeBinary, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class LoginClientTry(Base):
    __tablename__ = "login_client_tries"
    __table_args__ = (
        CheckConstraint("octet_length(client) = 32", name="client_is_a_hash"),
        Index("ix_login_client_tries_client_tried_at", "client", "tried_at"),
        Index("ix_login_client_tries_tried_at", "tried_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # HMAC-SHA256 of the address with the site's SECRET_KEY: no address in the database.
    client: Mapped[bytes] = mapped_column(LargeBinary)
    tried_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
