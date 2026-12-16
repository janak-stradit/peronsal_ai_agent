"""Per-request plumbing shared by the API and the HTML pages."""
from __future__ import annotations

from contextlib import contextmanager

from fastapi import Request

from . import accounts as acc
from .services import Ctx


@contextmanager
def tx(request: Request):
    """One database transaction per request: committed before the response is returned."""
    conn = request.app.state.connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def client(request: Request) -> acc.Client:
    return acc.Client(ip=request.client.host if request.client else None,
                      user_agent=request.headers.get("user-agent"))


def ctx(request: Request, conn) -> Ctx:
    return Ctx(conn=conn, settings=request.app.state.settings, send_mail=request.app.state.send_mail,
               client=client(request))
