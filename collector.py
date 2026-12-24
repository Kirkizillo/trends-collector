"""
Recolector de búsquedas relacionadas de Google Trends.

Lee de la base de datos qué toca buscar, pregunta a Google Trends y guarda el resultado.
Ni el código ni los logs dicen qué se busca, dónde, ni qué ha salido: solo cuántas filas.

Uso: python collector.py <grupo>
"""
import os
import sys
import time
from datetime import datetime, timedelta, timezone

from store import Store, Turso
from trends import Trends, classify, headlines

SAVE_WAITS = (0, 5, 20)             # segundos antes de cada intento de guardar
FINAL_WAITS = (0, 60, 180, 300)     # y al final del run, para lo que siga pendiente


def stamp(moment: datetime = None) -> str:
    return (moment or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")


def attempt(action, waits) -> bool:
    """Repite una escritura hasta que sale. Del error solo se imprime el tipo."""
    for seconds in waits:
        time.sleep(seconds)
        try:
            action()
            return True
        except Exception as error:
            print(f"  no se pudo guardar ({type(error).__name__})")
    return False


def due(countries: list, last_scans: dict, now: datetime) -> list:
    """
    [(país, [búsquedas])] que tocan ahora. Una búsqueda con `every_hours` se salta si ya
    trajo datos hace menos de ese tiempo: si un run falla, la recupera el siguiente.
    """
    def pending(country, search):
        hours = search.get("every_hours")
        if not hours:
            return True
        return last_scans.get((country["code"], search["term"]), "") < stamp(now - timedelta(hours=hours))
    plan = [(c, [s for s in c["searches"] if pending(c, s)]) for c in countries]
    return [(country, searches) for country, searches in plan if searches]


def collect(store: Store, group: str, make_trends=Trends, get_headlines=headlines) -> int:
    """Hace el run de un grupo. Devuelve el código de salida."""
    plan = store.plan()
    countries = plan.get("groups", {}).get(group)
    if not countries:
        print("::error::El plan de búsquedas no tiene este grupo")
        return 1
    todo = due(countries, store.last_scans(), datetime.now(timezone.utc))
    total = sum(len(searches) for _, searches in todo)
    print(f"{total} búsquedas pendientes")
    started = stamp()
    run_id = f"{started} {group}"
    unsaved, failed, position = [], 0, 0

    def start():
        store.start_run(run_id, group, started, total)
    if not attempt(start, SAVE_WAITS):
        unsaved.append(start)

    trends = make_trends(plan["wait_seconds"]) if todo else None
    for country, searches in todo:
        for search in searches:
            position += 1
            scan = {"position": position, "country": country["code"], "name": country["name"],
                    "term": search["term"], "timestamp": stamp(), "rows": [], "error": ""}
            try:
                scan["rows"] = trends.related(search["term"], country["code"], search["timeframe"])
                print(f"[{position}/{total}] {len(scan['rows'])} filas")
            except Exception as error:
                failed += 1
                scan["error"] = classify(error)
                print(f"[{position}/{total}] error: {scan['error']}")
            scan["saved_at"] = stamp()

            def save(scan=scan):
                store.save_scan(run_id, group, scan)
            if not attempt(save, SAVE_WAITS):
                unsaved.append(save)
        titles = get_headlines(country["code"])
        if titles:
            # Solo son contexto: si no se guardan, no se insiste
            attempt(lambda: store.save_headlines(run_id, country["code"], titles), (0,))

    lost = sum(not attempt(action, FINAL_WAITS) for action in unsaved)
    # Con algo sin guardar el run queda abierto: quien lo lea sabrá que está incompleto
    if lost or not attempt(lambda: store.finish_run(run_id, stamp()), FINAL_WAITS):
        print(f"::error::Quedan {lost} búsquedas sin guardar")
        return 1
    if total and failed == total:
        print("::error::Han fallado todas las búsquedas")
        return 1
    print("Terminado")
    return 0


def quiet_crash(kind, error, trace):
    """Un traceback podría enseñar una búsqueda: se imprime solo dónde y de qué tipo."""
    while trace and trace.tb_next:
        trace = trace.tb_next
    where = f"{os.path.basename(trace.tb_frame.f_code.co_filename)}:{trace.tb_lineno}" if trace else "?"
    print(f"::error::{kind.__name__} en {where}")


if __name__ == "__main__":
    sys.excepthook = quiet_crash
    sys.exit(collect(Store(Turso(os.environ["TURSO_DATABASE_URL"], os.environ["TURSO_AUTH_TOKEN"])),
                     sys.argv[1]))
