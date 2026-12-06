"""The monthly plan from the command line (and from GitHub Actions, on the 1st of each month).

    python -m trade_assistant.agent run      prepare this month's plan and save it as a draft
    python -m trade_assistant.agent show     print the latest plan (no AI call)
    python -m trade_assistant.agent translate  redo the Trade Republic plans of the latest plan (no AI call)
"""
from __future__ import annotations

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..data import store
from ..db import get_engine, init_db
from ..models import MonthlyPlan
from ..portfolio import service as portfolio
from . import pipeline


def _ensure_data(session: Session) -> None:
    """On an empty database (a test run), load the starting universe first."""
    if store.list_instruments(session):
        return
    from ..data.__main__ import main as data_main

    print("Base vide : chargement de l'univers de départ…")
    data_main(["seed"])


def _fresh_news(session: Session) -> None:
    """Today's news for the companies the agent will discuss (cheap: a few companies)."""
    from ..news import service as news
    from ..news.__main__ import watched

    for isin in sorted(watched(session)):
        instrument = store.get_instrument(session, isin)
        if instrument and instrument.kind == "stock":
            try:
                news.refresh(session, instrument)
            except Exception as e:  # news are a bonus for the plan, never a blocker
                session.rollback()
                print(f"Actualités indisponibles pour {isin} : {e}")


def run() -> int:
    init_db()
    with Session(get_engine()) as session:
        _ensure_data(session)
        _fresh_news(session)
        data = pipeline.run(session, lambda step: print(f"… {step}", flush=True))
        plan = pipeline.save(session, data)
        plan_id, model = plan.id, plan.model  # read while the session is open
    _print(data, plan_id, model)
    print("\nCe plan attend ta validation sur le site (Plan du mois). Rien n'a été exécuté.")
    return 0


def show() -> int:
    """The latest plan, as stored (no AI call)."""
    init_db()
    with Session(get_engine()) as session:
        plan = session.scalar(select(MonthlyPlan).order_by(MonthlyPlan.created_at.desc()).limit(1))
        if plan is None:
            print("Aucun plan enregistré.")
            return 1
        _print(plan.data, plan.id, plan.model)
        print(f"\nStatut : {plan.status}")
    return 0


def translate() -> int:
    """After a change of prices, rules or running plans: same decision, Trade Republic plans redone."""
    init_db()
    with Session(get_engine()) as session:
        plan = session.scalar(select(MonthlyPlan).order_by(MonthlyPlan.created_at.desc()).limit(1))
        if plan is None:
            print("Aucun plan enregistré.")
            return 1
        data = dict(plan.data)
        data.update(portfolio.realize(session, data["orders"], data.get("first_payment")))
        plan.data = data  # a new dict, so that the JSON column is saved
        session.commit()
        print(f"Plan n°{plan.id} : plans Trade Republic recalculés.")
        _print_trade(data)
    return 0


def _print_trade(data: dict) -> None:
    print("\nÀ faire dans Trade Republic :")
    for step in data.get("checklist", []):
        print(f"  - {step}")
    for note in data.get("plan_notes", []):
        print(f"    ({note})")


def _print(data: dict, plan_id: int, model: str | None) -> None:
    print(f"\nPlan n°{plan_id} ({data['month']}), préparé par : {model}")
    if data["fallback_reason"]:
        print(f"ATTENTION : {data['fallback_reason']}")
    for s in data["steps"]:
        status = "ok" if s["ok"] else "échec"
        print(f"  {s['role']:<8} {status} en {s['seconds']} s ({s.get('model') or s.get('error')})")
    print("\nPlans programmés proposés :")
    for o in data["orders"]:
        flag = f"  [chiffres non vérifiés : {o['unverified']}]" if o.get("unverified") else ""
        print(f"  {o['amount']:>5.0f} €  {o['name']} : {o.get('reason') or ''}{flag}")
    if data.get("summary"):
        print(f"\nDécision : {data['summary']}\nChangements : {data['changes']}")
        print(f"Ce qui me ferait changer d'avis : {data['change_my_mind']}")
    if data.get("analyst"):
        print("\nAnalyste :")
        for c in data["analyst"]["companies"]:
            print(f"  [{c['stance']}, confiance {c['confidence']}/3] {c['name']} : {c['thesis']} "
                  f"Risque : {c['risks']}")
    if data.get("critic"):
        print("\nAvocat du diable :")
        for o in data["critic"]:
            print(f"  [gravité {o['severity']}] {o['name']} : {o['text']}")
    if data.get("lesson"):
        print(f"\nLeçon du mois : {data['lesson']['title']}\n  {data['lesson']['text']}")
    _print_trade(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m trade_assistant.agent")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    sub.add_parser("show")
    sub.add_parser("translate")
    args = parser.parse_args(argv)
    return {"run": run, "show": show, "translate": translate}[args.command]()


if __name__ == "__main__":
    sys.exit(main())
