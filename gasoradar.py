#!/usr/bin/env python3
"""GasoRadar: gasolineras más baratas cerca de casa, con avisos al Pi Monitor.

Descarga los precios oficiales del Ministerio (geoportal de carburantes) varias veces al día,
guarda el histórico en SQLite y sirve un panel web para el móvil y el PC.
Avisa por el feed del Pi Monitor (http://127.0.0.1:8790/api/evento), que ya manda las
notificaciones al móvil, así que no necesita app propia.

Solo usa la librería estándar de Python 3.

    python3 gasoradar.py              # servidor + revisiones programadas
    python3 gasoradar.py revisar      # una revisión ahora y sale (para probar)
"""
import datetime as dt
import json
import math
import os
import secrets
import sqlite3
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

VERSION = "1.2"
BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("GASORADAR_CONFIG", os.path.join(BASE, "config.json"))
DATA_DIR = os.environ.get("GASORADAR_DATA", os.path.join(BASE, "data"))
API = "https://sedeaplicaciones.minetur.gob.es/ServiciosRESTCarburantes/PreciosCarburantes/EstacionesTerrestres/FiltroProvincia/{}"
FUENTE_LOCAL = os.environ.get("GASORADAR_FUENTE")  # para pruebas: carpeta con 39.json, 48.json…
PI_AGENT = os.environ.get("GASORADAR_PIAGENT", "http://127.0.0.1:8790")

# nombre en el panel -> campo de la API
COMBUSTIBLES = {
    "Gasolina 95": "Precio Gasolina 95 E5",
    "Gasolina 98": "Precio Gasolina 98 E5",
    "Gasóleo A": "Precio Gasoleo A",
    "Gasóleo Premium": "Precio Gasoleo Premium",
    "GLP": "Precio Gases licuados del petróleo",
}

DEFAULT_CFG = {
    "puerto": 8807,
    # centro de Limpias; se puede cambiar desde el panel
    "origen": {"nombre": "Limpias", "lat": 43.3626, "lon": -3.4211},
    "radio_km": 25,  # radio de los avisos
    "radio_max_km": 100,  # hasta dónde se guardan gasolineras (y máximo del selector del panel)
    "provincias_auto": True,  # elige las provincias según el punto de partida y radio_max_km
    "provincias": [39, 48],  # solo si provincias_auto es false
    "combustible": "Gasolina 95",
    "combustibles": ["Gasolina 95", "Gasóleo A"],
    "revisiones": ["07:45", "13:45", "19:45"],
    "resumen_diario": True,
    "umbral": {},  # {"Gasóleo A": 1.35}: aviso si la más barata baja de ahí
    "aviso_minimo_dias": 30,  # aviso si la más barata marca el mínimo de N días
    "guardar_dias": 400,
    # trayectos habituales: gasolineras de camino, a menos de ruta_tolerancia_km de la carretera
    "rutas": [
        {"id": "santander", "nombre": "Santander", "destino": {"lat": 43.4623, "lon": -3.8100}},
        {"id": "bilbao", "nombre": "Bilbao", "destino": {"lat": 43.2630, "lon": -2.9350}},
        {"id": "corrales", "nombre": "Los Corrales de Buelna", "destino": {"lat": 43.2620, "lon": -4.0640}},
    ],
    "ruta_tolerancia_km": 1.5,
    "token": "",
}

# Provincias del norte con su recuadro aproximado (lat_min, lat_max, lon_min, lon_max).
# Sirve para saber cuáles hay que descargar según el punto de partida y la distancia máxima.
PROVINCIAS = {
    1: ("Álava", 42.47, 43.22, -3.29, -2.24), 9: ("Burgos", 41.47, 43.20, -4.30, -2.86),
    20: ("Gipuzkoa", 42.89, 43.40, -2.61, -1.73), 24: ("León", 42.03, 43.24, -7.08, -4.73),
    26: ("La Rioja", 41.92, 42.65, -3.14, -1.68), 31: ("Navarra", 41.91, 43.32, -2.50, -0.72),
    33: ("Asturias", 42.88, 43.67, -7.18, -4.51), 34: ("Palencia", 41.75, 43.07, -4.95, -3.98),
    39: ("Cantabria", 42.75, 43.52, -4.85, -3.15), 42: ("Soria", 41.06, 42.13, -3.55, -1.78),
    47: ("Valladolid", 41.08, 42.33, -5.62, -3.98), 48: ("Bizkaia", 42.98, 43.46, -3.45, -2.41),
}

# Recorrido aproximado por si no se puede calcular la ruta real (OSRM): puntos de la autovía.
RUTAS_APROX = {
    "bilbao": [(43.392, -3.437), (43.383, -3.375), (43.394, -3.311), (43.372, -3.228), (43.352, -3.165),
               (43.322, -3.111), (43.300, -3.040), (43.293, -2.990), (43.270, -2.950)],
    "santander": [(43.392, -3.452), (43.403, -3.479), (43.418, -3.590), (43.394, -3.689), (43.388, -3.735),
                  (43.420, -3.790), (43.450, -3.805)],
    "corrales": [(43.392, -3.452), (43.403, -3.479), (43.418, -3.590), (43.394, -3.689), (43.388, -3.735),
                 (43.395, -3.850), (43.385, -3.950), (43.352, -4.040), (43.300, -4.055)],
}
OSRM = "https://router.project-osrm.org/route/v1/driving/{},{};{},{}?overview=full&geometries=geojson"

LOCK = threading.Lock()
ESTADO = {"ultima": None, "fecha_ministerio": None, "error": None, "n_estaciones": 0, "revisando": False}


# ---------------------------------------------------------------- configuración
def cargar_cfg():
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except FileNotFoundError:
        pass
    # rutas de fábrica guardadas en el orden antiguo -> orden nuevo (Santander, Bilbao, Corrales)
    if [r.get("id") for r in cfg.get("rutas") or []] == ["bilbao", "santander", "corrales"]:
        cfg["rutas"] = json.loads(json.dumps(DEFAULT_CFG["rutas"]))
    # la gasolina pasa a ser el combustible principal (una sola vez; luego manda lo que elijas en Ajustes)
    if not cfg.get("migr_gasolina"):
        cfg["combustible"] = "Gasolina 95"
        cfg["combustibles"] = ["Gasolina 95"] + [c for c in cfg.get("combustibles") or [] if c != "Gasolina 95"]
        cfg["migr_gasolina"] = True
        if os.path.exists(CONFIG_PATH):
            guardar_cfg(cfg)
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(18)
        guardar_cfg(cfg)
        print(f"Clave del panel (para cambiar ajustes): {cfg['token']}", flush=True)
    return cfg


def guardar_cfg(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG_PATH)


CFG = None


# ---------------------------------------------------------------- base de datos
def db():
    os.makedirs(DATA_DIR, exist_ok=True)
    con = sqlite3.connect(os.path.join(DATA_DIR, "gasoradar.db"), timeout=30)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS estaciones(
            id TEXT PRIMARY KEY, rotulo TEXT, direccion TEXT, localidad TEXT, municipio TEXT,
            provincia TEXT, cp TEXT, lat REAL, lon REAL, horario TEXT, visto TEXT);
        CREATE TABLE IF NOT EXISTS precios(
            id TEXT, fecha TEXT, combustible TEXT, precio REAL,
            PRIMARY KEY(id, fecha, combustible));
        CREATE INDEX IF NOT EXISTS precios_fc ON precios(fecha, combustible);
        CREATE TABLE IF NOT EXISTS avisos(clave TEXT PRIMARY KEY, cuando TEXT);
        """)


# ---------------------------------------------------------------- utilidades
def num(s):
    """'1,459' -> 1.459; '-3,42' -> -3.42; '' -> None"""
    try:
        return float((s or "").strip().replace(",", "."))
    except ValueError:
        return None


def precio(s):
    v = num(s)
    return v if v and 0.2 < v < 10 else None  # descarta vacíos y valores absurdos


def km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def hoy():
    return dt.date.today().isoformat()


def eur(v):
    return f"{v:.3f}".replace(".", ",") + " €"


SIGLAS = {"BP", "GM", "GNC", "GLP", "CC", "SL", "SA", "S/N", "KM", "PK", "CN", "N", "A", "E.S.", "ES"}
MINUSC = {"de", "del", "la", "las", "el", "los", "y", "en", "a"}


def titulo(s):
    """'RAMALES DE LA VICTORIA' -> 'Ramales de la Victoria'; respeta siglas como 'BP' y 'N-629'."""
    out = []
    for i, w in enumerate((s or "").split()):
        if w.upper() in SIGLAS or any(ch.isdigit() for ch in w):
            out.append(w.upper())
        elif i and w.lower() in MINUSC:
            out.append(w.lower())
        else:
            out.append(w.capitalize())
    return " ".join(out)


def provincias():
    """Las provincias cuya zona queda a menos de radio_max_km del punto de partida."""
    if not CFG.get("provincias_auto", True):
        return CFG["provincias"]
    o, r = CFG["origen"], float(CFG.get("radio_max_km", 100))
    res = []
    for pid, (_, la0, la1, lo0, lo1) in PROVINCIAS.items():
        la, lo = min(max(o["lat"], la0), la1), min(max(o["lon"], lo0), lo1)  # punto del recuadro más cercano
        if km(o["lat"], o["lon"], la, lo) <= r:
            res.append(pid)
    return res or CFG["provincias"]  # fuera del norte: las de la config


def radio_vista(v):
    """Radio pedido por el panel, sin pasar de la distancia máxima guardada."""
    try:
        return max(1.0, min(float(v), float(CFG.get("radio_max_km", 100))))
    except (TypeError, ValueError):
        return float(CFG["radio_km"])


# ---------------------------------------------------------------- descarga
def descargar(prov):
    if FUENTE_LOCAL:
        ruta = os.path.join(FUENTE_LOCAL, f"{prov}.json")
        if not os.path.exists(ruta):
            return {"ListaEESSPrecio": []}
        with open(ruta, encoding="utf-8-sig") as f:
            return json.load(f)
    req = urllib.request.Request(API.format(f"{int(prov):02d}"), headers={
        "Accept": "application/json", "User-Agent": "GasoRadar/1.0 (Raspberry Pi)"})
    ultimo = None
    for intento in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8-sig"))
        except Exception as e:  # el servidor del Ministerio a veces tarda o corta
            ultimo = e
            time.sleep(10 * (intento + 1))
    raise RuntimeError(f"No se pudo descargar la provincia {prov}: {ultimo}")


def revisar(avisar=True):
    """Descarga, guarda y avisa. Devuelve un resumen."""
    if ESTADO["revisando"]:
        return {"ok": False, "error": "Ya hay una revisión en marcha"}
    ESTADO["revisando"] = True
    try:
        filas, fecha_min = [], None
        for prov in provincias():
            d = descargar(prov)
            fecha_min = d.get("Fecha") or fecha_min
            filas += d.get("ListaEESSPrecio") or []
        if not filas:
            raise RuntimeError("El Ministerio no ha devuelto gasolineras")
        f, visto = hoy(), dt.datetime.now().isoformat(timespec="seconds")
        o, rmax = CFG["origen"], float(CFG.get("radio_max_km", 100)) + 2
        n = 0
        with LOCK, db() as c:
            for e in filas:
                if (e.get("Tipo Venta") or "P") != "P":  # solo venta al público
                    continue
                lat, lon = num(e.get("Latitud")), num(e.get("Longitud (WGS84)"))
                if lat is None or lon is None or km(o["lat"], o["lon"], lat, lon) > rmax:
                    continue  # solo se guardan las que están dentro de la distancia máxima
                eid = str(e.get("IDEESS"))
                c.execute("""INSERT INTO estaciones VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET rotulo=excluded.rotulo, direccion=excluded.direccion,
                    localidad=excluded.localidad, municipio=excluded.municipio, provincia=excluded.provincia,
                    cp=excluded.cp, lat=excluded.lat, lon=excluded.lon, horario=excluded.horario, visto=excluded.visto""",
                          (eid, titulo(e.get("Rótulo")), titulo(e.get("Dirección")), titulo(e.get("Localidad")),
                           titulo(e.get("Municipio")), titulo(e.get("Provincia")), e.get("C.P."), lat, lon,
                           e.get("Horario"), visto))
                for nombre, campo in COMBUSTIBLES.items():
                    p = precio(e.get(campo))
                    if p:
                        c.execute("INSERT OR REPLACE INTO precios VALUES(?,?,?,?)", (eid, f, nombre, p))
                n += 1
            limite = (dt.date.today() - dt.timedelta(days=int(CFG.get("guardar_dias", 400)))).isoformat()
            c.execute("DELETE FROM precios WHERE fecha < ?", (limite,))
        ESTADO.update(ultima=visto, fecha_ministerio=fecha_min, error=None, n_estaciones=n)
        print(f"{visto} revisión: {n} gasolineras ({fecha_min})", flush=True)
        latido()
        if avisar:
            comprobar_avisos()
        return {"ok": True, "estaciones": n, "fecha": fecha_min}
    except Exception as e:
        ESTADO["error"] = str(e)
        print(f"Error en la revisión: {e}", flush=True)
        return {"ok": False, "error": str(e)}
    finally:
        ESTADO["revisando"] = False


# ---------------------------------------------------------------- rutas
_GEO = {}


def ruta_def(rid):
    return next((r for r in CFG.get("rutas") or [] if r["id"] == rid), None)


def geometria(rid):
    """Recorrido de Limpias al destino: puntos de la carretera (OSRM) y longitud.
    Se calcula una vez y se guarda en data/; si OSRM no responde, usa un trazado aproximado."""
    r = ruta_def(rid)
    if not r:
        return None
    o, d = CFG["origen"], r["destino"]
    clave = f"{o['lat']:.4f},{o['lon']:.4f}>{d['lat']:.4f},{d['lon']:.4f}"
    g = _GEO.get(rid)
    if g and g["clave"] == clave and (g["fuente"] == "osrm" or time.time() - g["t"] < 3600):
        return g
    ruta_f = os.path.join(DATA_DIR, f"ruta-{rid}.json")
    try:
        with open(ruta_f) as f:
            g = json.load(f)
        if g.get("clave") == clave:
            g["t"] = time.time()
            _GEO[rid] = prep(g)
            return _GEO[rid]
    except (OSError, ValueError):
        pass
    try:
        req = urllib.request.Request(OSRM.format(o["lon"], o["lat"], d["lon"], d["lat"]),
                                     headers={"User-Agent": "GasoRadar/1.1 (Raspberry Pi)"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            j = json.loads(resp.read())
        pts = [(la, lo) for lo, la in j["routes"][0]["geometry"]["coordinates"]]
        g = {"clave": clave, "fuente": "osrm", "puntos": simplificar(pts)}
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(ruta_f, "w") as f:
            json.dump(g, f)
    except Exception as e:
        print(f"Ruta {rid}: no se pudo calcular con OSRM ({e}); uso la aproximada", flush=True)
        pts = [(o["lat"], o["lon"])] + RUTAS_APROX.get(rid, []) + [(d["lat"], d["lon"])]
        g = {"clave": clave, "fuente": "aprox", "puntos": pts}
    g["t"] = time.time()
    _GEO[rid] = prep(g)
    return _GEO[rid]


def simplificar(pts, paso_km=0.15):
    out = [pts[0]]
    for p in pts[1:]:
        if km(out[-1][0], out[-1][1], p[0], p[1]) >= paso_km:
            out.append(p)
    if out[-1] != pts[-1]:
        out.append(pts[-1])
    return out


def prep(g):
    """Proyecta los puntos a km (plano local) y acumula la distancia, para medir rápido."""
    lat0 = g["puntos"][0][0]
    kx, ky = 111.32 * math.cos(math.radians(lat0)), 110.57
    xy = [(lo * kx, la * ky) for la, lo in g["puntos"]]
    acum = [0.0]
    for a, b in zip(xy, xy[1:]):
        acum.append(acum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    g.update(_xy=xy, _acum=acum, _k=(kx, ky), km=round(acum[-1], 1))
    return g


def a_ruta(g, lat, lon):
    """(distancia a la carretera en km, kilómetro del trayecto donde queda)."""
    kx, ky = g["_k"]
    px, py = lon * kx, lat * ky
    mejor = (1e9, 0.0)
    for i, (a, b) in enumerate(zip(g["_xy"], g["_xy"][1:])):
        dx, dy = b[0] - a[0], b[1] - a[1]
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - a[0]) * dx + (py - a[1]) * dy) / l2))
        d = math.hypot(px - (a[0] + t * dx), py - (a[1] + t * dy))
        if d < mejor[0]:
            mejor = (d, g["_acum"][i] + t * math.sqrt(l2))
    return mejor


def zona(radio=None, ruta=None, tol=None):
    """Filtro de gasolineras: cerca de casa (radio) o de camino (ruta + tolerancia)."""
    o = CFG["origen"]
    if ruta:
        g = geometria(ruta)
        if not g:
            raise ValueError("Ruta desconocida")
        tol = max(0.2, min(float(tol or CFG.get("ruta_tolerancia_km", 1.5)), 10))

        def f(lat, lon):
            d, pos = a_ruta(g, lat, lon)
            return {"desvio": round(d, 1), "pos": round(pos, 1), "km": round(km(o["lat"], o["lon"], lat, lon), 1)} if d <= tol else None
        return f
    radio = float(radio or CFG["radio_km"])

    def f(lat, lon):
        d = km(o["lat"], o["lon"], lat, lon)
        return {"km": round(d, 1)} if d <= radio else None
    return f


# ---------------------------------------------------------------- consultas
def cercanas(combustible, fecha=None, radio=None, ruta=None, tol=None):
    """Gasolineras de la zona (radio o ruta) con precio de ese combustible en la fecha (hoy por defecto)."""
    dentro = zona(radio, ruta, tol)
    fecha = fecha or ultima_fecha()
    if not fecha:
        return []
    with db() as c:
        rows = c.execute("""SELECT e.*, p.precio FROM precios p JOIN estaciones e ON e.id = p.id
                            WHERE p.fecha = ? AND p.combustible = ?""", (fecha, combustible)).fetchall()
    res = []
    for r in rows:
        extra = dentro(r["lat"], r["lon"])
        if extra:
            res.append({**dict(r), **extra})
    res.sort(key=lambda x: (x["precio"], x["km"]))
    return res


def ultima_fecha():
    with db() as c:
        r = c.execute("SELECT MAX(fecha) f FROM precios").fetchone()
    return r["f"] if r else None


def historial(combustible, dias=30, radio=None, ruta=None, tol=None):
    """Por día: la más barata y la media de la zona (radio o ruta)."""
    dentro, cache = zona(radio, ruta, tol), {}
    desde = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
    with db() as c:
        rows = c.execute("""SELECT p.fecha, p.precio, e.lat, e.lon, e.rotulo, e.localidad FROM precios p
                            JOIN estaciones e ON e.id = p.id WHERE p.combustible = ? AND p.fecha >= ?""",
                         (combustible, desde)).fetchall()
    dias_ = {}
    for r in rows:
        k = (r["lat"], r["lon"])
        if k not in cache:
            cache[k] = dentro(*k) is not None
        if cache[k]:
            dias_.setdefault(r["fecha"], []).append((r["precio"], r["rotulo"], r["localidad"]))
    out = []
    for f in sorted(dias_):
        v = dias_[f]
        m = min(v)
        out.append({"fecha": f, "min": m[0], "media": round(sum(x[0] for x in v) / len(v), 3),
                    "donde": f"{m[1]} ({m[2]})", "n": len(v)})
    return out


def historial_estacion(eid, combustible, dias=30):
    desde = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
    with db() as c:
        return [dict(r) for r in c.execute(
            "SELECT fecha, precio FROM precios WHERE id=? AND combustible=? AND fecha>=? ORDER BY fecha",
            (eid, combustible, desde))]


# ---------------------------------------------------------------- avisos
def evento(titulo_, msg, prio=3):
    try:
        body = json.dumps({"bot": "gasoradar", "titulo": titulo_, "msg": msg, "prio": prio, "cat": "otros"}).encode()
        req = urllib.request.Request(PI_AGENT + "/api/evento", data=body, headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:  # sin Pi Monitor no pasa nada: el panel sigue funcionando
        print(f"(aviso no enviado al Pi Monitor: {e}) {titulo_} · {msg}", flush=True)


def latido():
    try:
        req = urllib.request.Request(PI_AGENT + "/api/latido", data=b'{"bot":"gasoradar"}',
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        pass


def ya_avisado(clave):
    with db() as c:
        if c.execute("SELECT 1 FROM avisos WHERE clave=?", (clave,)).fetchone():
            return True
        c.execute("INSERT INTO avisos VALUES(?,?)", (clave, dt.datetime.now().isoformat(timespec="seconds")))
        c.execute("DELETE FROM avisos WHERE cuando < ?", ((dt.date.today() - dt.timedelta(days=60)).isoformat(),))
    return False


def comprobar_avisos():
    f = ultima_fecha()
    if f != hoy():
        return
    lineas = []
    for comb in CFG.get("combustibles") or [CFG["combustible"]]:
        lista = cercanas(comb, f)
        if not lista:
            continue
        b = lista[0]
        donde = f"{b['rotulo']} {b['localidad']} ({b['km']:g} km)".replace(".", ",")
        lineas.append(f"{comb}: {eur(b['precio'])} en {donde}")

        umbral = (CFG.get("umbral") or {}).get(comb)
        if umbral and b["precio"] <= float(umbral) and not ya_avisado(f"umbral|{comb}|{f}"):
            evento(f"⛽ {comb} a {eur(b['precio'])}", f"Por debajo de tu límite de {eur(float(umbral))}: {donde}", 4)

        n = int(CFG.get("aviso_minimo_dias") or 0)
        if n:
            h = [x["min"] for x in historial(comb, n) if x["fecha"] < f]
            if len(h) >= min(7, n) and b["precio"] < min(h) and not ya_avisado(f"minimo|{comb}|{f}"):
                evento(f"⛽ {comb}: mínimo de {n} días", f"{eur(b['precio'])} en {donde} (antes {eur(min(h))})", 3)

    for r in CFG.get("rutas") or []:
        try:
            lista = cercanas(CFG["combustible"], f, ruta=r["id"])
        except Exception:
            continue
        if lista:
            b = lista[0]
            lineas.append(f"Camino a {r['nombre']}: {eur(b['precio'])} en {b['rotulo']} {b['localidad']}")

    if CFG.get("resumen_diario") and lineas and not ya_avisado(f"resumen|{f}"):
        evento("⛽ Gasolineras más baratas hoy", "\n".join(lineas), 2)


# ---------------------------------------------------------------- planificador
def planificador():
    """Revisa a las horas de la config. Al arrancar no repite las horas ya pasadas del día:
    solo hace una revisión si aún no hay datos de hoy."""
    ahora = dt.datetime.now()
    hechas = {f"{ahora.date()}|{h}" for h in CFG.get("revisiones") or [] if h <= ahora.strftime("%H:%M")}
    if ultima_fecha() != hoy():
        revisar()
    while True:
        ahora = dt.datetime.now()
        hh, dia = ahora.strftime("%H:%M"), str(ahora.date())
        for h in CFG.get("revisiones") or []:
            clave = f"{dia}|{h}"
            if hh >= h and clave not in hechas:
                hechas.add(clave)
                revisar()
        hechas = {k for k in hechas if k.startswith(dia)}
        if ahora.minute % 10 == 0:
            latido()
        time.sleep(60 - ahora.second)


# ---------------------------------------------------------------- servidor web
class H(BaseHTTPRequestHandler):
    server_version = "GasoRadar/" + VERSION

    def log_message(self, *a):
        pass

    def send(self, code, data, ctype="application/json; charset=utf-8"):
        body = data if isinstance(data, bytes) else (
            json.dumps(data, ensure_ascii=False).encode() if not isinstance(data, str) else data.encode())
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        comb = q.get("comb") if q.get("comb") in COMBUSTIBLES else CFG["combustible"]
        if u.path in ("/", "/index.html"):
            with open(os.path.join(BASE, "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if u.path == "/api/estado":
            if not ESTADO["ultima"]:
                with db() as c:
                    r = c.execute("SELECT MAX(visto) v FROM estaciones").fetchone()
                ESTADO["ultima"] = r["v"] if r else None
            return self.send(200, {**ESTADO, "version": VERSION, "fecha_datos": ultima_fecha(), "hoy": hoy(),
                                   "config": publica(), "provincias": [PROVINCIAS.get(p, (str(p),))[0] for p in provincias()]})
        if u.path == "/api/gasolineras":
            r = radio_vista(q.get("radio"))
            try:
                lista = cercanas(comb, radio=r, ruta=q.get("ruta"), tol=q.get("tol"))
            except ValueError as e:
                return self.send(400, {"error": str(e)})
            g = geometria(q["ruta"]) if q.get("ruta") else None
            return self.send(200, {"combustible": comb, "fecha": ultima_fecha(), "radio": r, "lista": lista,
                                   "ruta": {"km": g["km"], "fuente": g["fuente"]} if g else None})
        if u.path == "/api/historial":
            try:
                dias = max(7, min(int(q.get("dias", 30)), 400))
            except ValueError:
                dias = 30
            if q.get("id"):
                return self.send(200, {"combustible": comb, "puntos": historial_estacion(q["id"], comb, dias)})
            try:
                return self.send(200, {"combustible": comb, "dias": historial(
                    comb, dias, radio_vista(q.get("radio")), ruta=q.get("ruta"), tol=q.get("tol"))})
            except ValueError as e:
                return self.send(400, {"error": str(e)})
        return self.send(404, {"error": "No existe"})

    def do_POST(self):
        u = urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            return self.send(400, {"error": "JSON no válido"})
        if (self.headers.get("X-Token") or data.get("token")) != CFG["token"]:
            return self.send(401, {"error": "Clave incorrecta"})
        if u.path == "/api/revisar":
            return self.send(200, revisar())
        if u.path == "/api/config":
            return self.send(*cambiar_cfg(data))
        return self.send(404, {"error": "No existe"})


def publica():
    c = {k: v for k, v in CFG.items() if k != "token"}
    c["todos_combustibles"] = list(COMBUSTIBLES)
    return c


def cambiar_cfg(d):
    nuevo = dict(CFG)
    try:
        if "origen" in d:
            o = d["origen"]
            lat, lon = float(o["lat"]), float(o["lon"])
            if not (35 < lat < 44.5 and -10 < lon < 5):
                raise ValueError("Ese punto no está en España")
            nuevo["origen"] = {"nombre": str(o.get("nombre") or "Casa")[:40], "lat": lat, "lon": lon}
        if "radio_max_km" in d:
            nuevo["radio_max_km"] = max(5, min(float(d["radio_max_km"]), 150))
        if "radio_km" in d:
            nuevo["radio_km"] = max(1, min(float(d["radio_km"]), nuevo.get("radio_max_km", 100)))
        if "combustible" in d:
            if d["combustible"] not in COMBUSTIBLES:
                raise ValueError("Combustible no válido")
            nuevo["combustible"] = d["combustible"]
        if "combustibles" in d:
            nuevo["combustibles"] = [x for x in d["combustibles"] if x in COMBUSTIBLES][:5]
        if "umbral" in d:
            nuevo["umbral"] = {k: round(float(v), 3) for k, v in (d["umbral"] or {}).items()
                               if k in COMBUSTIBLES and v not in (None, "", 0)}
        if "resumen_diario" in d:
            nuevo["resumen_diario"] = bool(d["resumen_diario"])
        if "ruta_tolerancia_km" in d:
            nuevo["ruta_tolerancia_km"] = max(0.2, min(float(d["ruta_tolerancia_km"]), 10))
        if "aviso_minimo_dias" in d:
            nuevo["aviso_minimo_dias"] = max(0, min(int(d["aviso_minimo_dias"]), 365))
        if "revisiones" in d:
            hs = sorted({dt.datetime.strptime(h.strip(), "%H:%M").strftime("%H:%M") for h in d["revisiones"] if h.strip()})
            if not hs:
                raise ValueError("Pon al menos una hora")
            nuevo["revisiones"] = hs[:8]
    except (KeyError, TypeError, ValueError) as e:
        return 400, {"error": str(e) or "Datos no válidos"}
    ampliar = (nuevo.get("radio_max_km") != CFG.get("radio_max_km") or nuevo["origen"] != CFG["origen"])
    CFG.clear()
    CFG.update(nuevo)
    guardar_cfg(CFG)
    if ampliar:  # zona nueva o más grande: descarga ya para no esperar a la próxima revisión
        threading.Thread(target=revisar, kwargs={"avisar": False}, daemon=True).start()
    return 200, {"ok": True, "config": publica()}


def main():
    global CFG
    CFG = cargar_cfg()
    init_db()
    if len(sys.argv) > 1 and sys.argv[1] == "revisar":
        r = revisar(avisar="--sin-avisos" not in sys.argv)
        print(json.dumps(r, ensure_ascii=False))
        for comb in CFG.get("combustibles") or [CFG["combustible"]]:
            for e in cercanas(comb)[:5]:
                print(f"  {comb:12} {eur(e['precio'])}  {e['rotulo']} · {e['localidad']} ({e['km']} km)")
        return
    threading.Thread(target=planificador, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", int(CFG["puerto"])), H)
    print(f"GasoRadar {VERSION} en el puerto {CFG['puerto']}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
