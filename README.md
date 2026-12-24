# Recolector de Google Trends

Pregunta a Google Trends por las búsquedas relacionadas y las guarda en una base de datos (Turso).

Qué se busca, dónde y cada cuánto está en la base de datos, no aquí. Los logs solo dicen cuántas
filas ha traído cada búsqueda.

- `collector.py`: decide qué toca, busca y guarda.
- `trends.py`: las consultas a Google Trends.
- `store.py`: la base de datos.

Necesita dos secretos en GitHub (Settings → Secrets and variables → Actions):
`TURSO_DATABASE_URL` y `TURSO_AUTH_TOKEN`.

Pruebas: `pip install -r requirements.txt -r requirements-dev.txt` y `pytest`.
