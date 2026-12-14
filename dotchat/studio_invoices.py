"""Aplicación local de facturas. Ejecutar con python -I -B app.py."""
from contextlib import closing
from datetime import date
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import sqlite3
from urllib.parse import parse_qs


def money(cents):
    return f"{cents // 100},{cents % 100:02d} €"


def parse_invoice(form):
    client = form.get("client", [""])[0].strip()
    if not 1 <= len(client) <= 120:
        raise ValueError("Indica el nombre del cliente.")
    columns = [form.get(k, []) for k in ("description", "units", "price")]
    if not 1 <= len(columns[0]) <= 40 or len({len(c) for c in columns}) != 1:
        raise ValueError("La factura necesita entre 1 y 40 conceptos completos.")
    lines = []
    for description, units, price in zip(*columns):
        description = description.strip()
        if not 1 <= len(description) <= 160 or not re.fullmatch(r"[1-9][0-9]{0,4}", units):
            raise ValueError("Revisa el concepto y las unidades.")
        if not re.fullmatch(r"[0-9]{1,8}([.,][0-9]{1,2})?", price):
            raise ValueError("Indica un precio en euros con un máximo de dos decimales.")
        euros, _, decimals = price.replace(",", ".").partition(".")
        cents = int(euros) * 100 + int(decimals.ljust(2, "0"))
        lines.append((description, int(units), cents))
    return client, lines


def save_invoice(database, form):
    client, lines = parse_invoice(form)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("INSERT OR IGNORE INTO clients (name) VALUES (?)", (client,))
        cursor = db.execute("INSERT INTO invoices (client, created) VALUES (?, ?)", (client, date.today().isoformat()))
        invoice = cursor.lastrowid
        db.executemany("INSERT INTO items (invoice, description, units, cents) VALUES (?, ?, ?, ?)",
                       [(invoice, *line) for line in lines])
        return invoice


def invoice_page(database, base, number=None, warning=""):
    with closing(sqlite3.connect(database)) as db:
        clients = "".join(f'<option value="{escape(name)}"></option>'
                          for name, in db.execute("SELECT name FROM clients ORDER BY name"))
        history = "".join(
            f'<a class="receipt" href="{base}{i}"><strong>#{i:04d} · {escape(name)}</strong>'
            f'<span>{escape(date_text)} · {money(total)}</span></a>'
            for i, name, date_text, total in db.execute(
                "SELECT i.id, i.client, i.created, SUM(t.units*t.cents) FROM invoices i "
                "JOIN items t ON t.invoice=i.id GROUP BY i.id ORDER BY i.id DESC"))
        if number is not None:
            invoice = db.execute("SELECT client, created FROM invoices WHERE id=?", (number,)).fetchone()
            if not invoice:
                return None
            rows = db.execute("SELECT description, units, cents FROM items WHERE invoice=? ORDER BY rowid",
                              (number,)).fetchall()

    if number is None:
        panel = f"""<h1>Nueva factura</h1><p role="alert">{escape(warning)}</p>
<form action="{base}guardar" method="post">
<label>Cliente<input name="client" required maxlength="120" list="clients" placeholder="Nombre o razón social"></label>
<datalist id="clients">{clients}</datalist><h2>Conceptos</h2>
<div id="items"><div class="item">
<label>Descripción<input required name="description" maxlength="160" placeholder="Producto o servicio"></label>
<label>Unidades<input required type="number" min="1" max="99999" name="units" value="1"></label>
<label>Precio (€)<input required inputmode="decimal" name="price" placeholder="0,00"></label>
<button type="button" class="remove" aria-label="Quitar concepto">×</button></div></div>
<button type="button" id="more">+ Añadir concepto</button>
<div class="total">Total <output>0,00 €</output></div><button class="primary">Guardar factura</button></form>
<script>
const items = document.querySelector('#items');
const more = document.querySelector('#more');
function update() {{
  let total = 0n, valid = true;
  for (const row of items.children) {{
    const price = row.querySelector('[name=price]').value.replace(',', '.');
    const units = row.querySelector('[name=units]').value;
    if (/^[0-9]{{1,8}}([.][0-9]{{1,2}})?$/.test(price || '0') && /^[1-9][0-9]{{0,4}}$/.test(units)) {{
      const [euros, decimals = ''] = (price || '0').split('.');
      total += (BigInt(euros) * 100n + BigInt(decimals.padEnd(2, '0'))) * BigInt(units);
    }} else valid = false;
    row.querySelector('button').disabled = items.children.length === 1;
  }}
  more.disabled = items.children.length >= 40;
  document.querySelector('output').value = valid
    ? (total / 100n).toLocaleString('es-ES') + ',' + String(total % 100n).padStart(2, '0') + ' €'
    : 'Revisa los importes';
}}
more.onclick = () => {{
  const row = items.firstElementChild.cloneNode(true);
  for (const field of row.querySelectorAll('input')) field.value = field.name === 'units' ? '1' : '';
  items.append(row);
  row.querySelector('input').focus();
  update();
}};
items.onclick = event => {{
  if (event.target.matches('button') && items.children.length > 1) event.target.closest('.item').remove();
  update();
}};
items.oninput = update;
update();
</script>"""
    else:
        body = "".join(f"<tr><td>{escape(name)}</td><td>{n} × {money(c)}</td><td>{money(n*c)}</td></tr>"
                       for name, n, c in rows)
        total = sum(n * c for _, n, c in rows)
        panel = f"""<h1>Factura #{number:04d}</h1><p>{escape(invoice[0])} · {escape(invoice[1])}</p>
<table><thead><tr><th>Concepto</th><th>Unidades × precio</th><th>Importe</th></tr></thead><tbody>{body}</tbody></table>
<div class="total">Total <strong>{money(total)}</strong></div>
<a class="primary" href="{base}">Nueva factura</a>"""
    return f"""<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Facturas</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;color:#163f37;background:#edf3ef;font:16px/1.5 Inter,system-ui,sans-serif}}
main{{margin:6vh auto;padding:0 20px;max-width:1080px;display:grid;grid-template-columns:2.4fr 1fr;gap:24px}}
section,aside{{min-width:0;background:white;border-radius:20px;padding:clamp(18px,3vw,34px);align-self:start}}
h1,h2{{margin:0 0 16px;letter-spacing:-.03em}}h2{{font-size:1.15rem}}form{{display:grid;gap:14px}}
label{{font-size:.84rem;font-weight:600;min-width:0}}input,button,.primary{{font:inherit;border:0;border-radius:8px;padding:11px}}
input{{margin-top:5px;width:100%;border:1px solid #b7cfc2;font-size:1rem;font-weight:400}}
button,.primary{{background:#ebf3ee;color:#165343;cursor:pointer;font-weight:600;text-align:center}}
button:disabled{{opacity:.4;cursor:default}}.primary{{background:#12624f;color:white;display:block}}
.item{{display:grid;grid-template-columns:2fr 1fr 1fr auto;gap:10px;align-items:end;margin-bottom:10px}}
.total{{display:flex;justify-content:space-between;font-size:1.4rem;margin:20px 0;font-weight:700}}
a{{color:inherit;text-decoration:none}}.receipt{{display:grid;padding:16px 0;border-top:1px solid #dfeae3}}
.receipt:hover{{color:#047759}}.receipt span{{font-size:.86rem;color:#48675c}}p[role=alert]{{color:#a03920}}
table{{width:100%;border-collapse:collapse;font-size:.95rem}}td,th{{text-align:left;padding:10px 0;border-bottom:1px solid #dfeae3}}
td:last-child,th:last-child{{text-align:right}}td,aside,p{{overflow-wrap:anywhere}}
@media(max-width:800px){{main{{grid-template-columns:1fr;margin:18px auto}}.item{{grid-template-columns:1fr 1fr auto}}.item label:first-child{{grid-column:1/-1}}}}
</style><main><section>{panel}</section><aside><h2>Facturas guardadas</h2>
{history or '<p>La primera factura aparecerá aquí.</p>'}</aside></main></html>"""


def make_server(database):
    """Serve only this application on a random loopback port and an unguessable path."""
    db_file = Path(database)
    with closing(sqlite3.connect(db_file)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS clients (name TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS invoices (id INTEGER PRIMARY KEY, client TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS items (invoice INTEGER, description TEXT, units INTEGER, cents INTEGER);
        """)
    base = "/" + secrets.token_urlsafe(24) + "/"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def allowed(self):
            return self.headers.get("Host") == host and self.path.startswith(base)

        def render(self, page, code=200):
            body = page.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                             "style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.allowed():
                return self.send_error(404)
            slug = self.path[len(base):]
            if slug and not re.fullmatch(r"[1-9][0-9]{0,17}", slug):
                return self.send_error(404)
            page = invoice_page(db_file, base, int(slug) if slug else None)
            if page is None:
                return self.send_error(404)
            self.render(page)

        def do_POST(self):
            if not self.allowed() or self.path != base + "guardar":
                return self.send_error(404)
            if self.headers.get("Origin", origin) != origin:
                return self.send_error(403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 100000:
                    return self.send_error(413)
                fields = parse_qs(self.rfile.read(size).decode("utf-8"), keep_blank_values=True, max_num_fields=121)
                number = save_invoice(db_file, fields)
            except ValueError as exc:
                return self.render(invoice_page(db_file, base, warning=str(exc)), 400)
            self.send_response(303)
            self.send_header("Location", base + str(number))
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host = f"127.0.0.1:{server.server_port}"
    origin = "http://" + host
    server.url = origin + base
    return server


if __name__ == "__main__":
    with make_server(Path(__file__).with_name("facturas.sqlite")) as app:
        print(app.url, flush=True)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass
