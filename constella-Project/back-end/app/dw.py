from __future__ import annotations

import logging
from typing import Any


logger = logging.getLogger(__name__)


def refresh_dw_safely(conn: Any) -> bool:
    """Refresh warehouse facts after an operational commit without failing the API call."""
    refresh_cur = None
    try:
        refresh_cur = conn.cursor()
        refresh_cur.execute("SELECT dw.refresh_dw();")
        conn.commit()
        return True
    except Exception as exc:
        # The operational transaction was already committed. Roll back only the
        # failed refresh transaction and allow the successful API response through.
        try:
            conn.rollback()
        except Exception:
            pass
        logger.warning("Data warehouse refresh failed: %s", exc)
        return False
    finally:
        if refresh_cur is not None:
            refresh_cur.close()
