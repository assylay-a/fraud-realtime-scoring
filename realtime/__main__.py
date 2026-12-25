"""Command line.

    python -m realtime prepare    get the data, train the model, set the limits
    python -m realtime check      compare the live inputs with the SQL ones
    python -m realtime serve      start the service and its screen
    python -m realtime replay     send a month of payments to the running service
"""
from __future__ import annotations

import argparse
import sys


def serve(host: str, port: int, fresh: bool) -> None:
    import logging

    import uvicorn

    from .common import DATA, load_yaml
    from .model import Model
    from .prepare import START, load_start
    from .rules import Rules
    from .scorer import Scorer
    from .service import create_app
    from .store import Store

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not START.exists():
        raise SystemExit("Run this first: python -m realtime prepare")
    path = DATA / "service.sqlite"
    if fresh:
        for suffix in ("", "-wal", "-shm"):
            path.with_name(path.name + suffix).unlink(missing_ok=True)
    totals, start_id = load_start()
    try:
        model = Model(DATA)
    except Exception:
        logging.exception("the model could not be loaded; the rules will decide")
        model = None
    scorer = Scorer(totals, model, Rules(load_yaml("rules.yaml")), Store(path, start_id))
    logging.info("Recovered %s stored messages. Screen: http://%s:%s", f"{scorer.recovered:,}", host, port)
    uvicorn.run(create_app(scorer), host=host, port=port, access_log=False, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(prog="realtime", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare")
    sub.add_parser("check")
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1", help="the service has no login, so keep it on this computer")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--fresh", action="store_true", help="forget the payments sent so far")
    r = sub.add_parser("replay")
    r.add_argument("--url", default="http://127.0.0.1:8000")
    r.add_argument("--rate", type=float, help="payments per second; the default is as fast as possible")
    r.add_argument("--limit", type=int, help="stop after this many payments")
    r.add_argument("--save", action="store_true", help="write results/replay.md")
    a = parser.parse_args()
    if a.command == "prepare":
        from .prepare import prepare
        prepare()
    elif a.command == "check":
        from .check import check
        sys.exit(0 if check() else 1)
    elif a.command == "serve":
        serve(a.host, a.port, a.fresh)
    else:
        from .replay import replay
        replay(a.url, a.rate, a.limit, a.save)


if __name__ == "__main__":
    main()
