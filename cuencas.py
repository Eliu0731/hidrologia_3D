"""Cuencas hidrográficas completas como zona del mapa, en vez de una provincia.

    import cuencas as cu
    ruta = cu.obtener("https://drive.google.com/file/d/…/view")      # enlace de Drive o ruta del .gpkg / .shp / .geojson (o zip)
    cu.lista(ruta)                                                    # [("Río Dulce · 154 km²", "24"), …] de la más pequeña a la más grande
    geom = cu.limite(ruta, "24"); cu.nombre(ruta, "24")               # polígono en EPSG:32619 y «Cuenca del río Dulce»

El archivo puede tener cualquier sistema de coordenadas (se pasa a UTM 19N). El nombre de cada cuenca se toma del primer campo
que parezca un nombre (NOMBRE, NAME, CUENCA…); si varias se llaman igual («CUENCA COSTERA») se distinguen por su número."""
import os, re, unicodedata
import numpy as np

EPSG = 32619
CAMPOS_NOMBRE = ("nombre", "name", "nom", "cuenca", "nombre_cue", "nom_cuenca", "basin", "rio", "río")
# nombres que no son de un río: la cuenca se llama así tal cual («Laguna Oviedo», «Isla Beata», «Cuenca costera»)
NO_RIO = ("cuenca", "laguna", "lago", "isla", "los haitises", "bahia", "bahía", "costera", "embalse", "presa")


def _norm(t):
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", str(t).lower()).encode("ascii", "ignore").decode()).strip()


REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "datos", "cuencas.gpkg")   # cuencas que trae el repositorio

def obtener(fuente, trabajo="trabajo_hidro", progreso=None):
    """Ruta local del archivo de cuencas (enlace de Drive compartido o ruta). Sin fuente, las cuencas que trae el repositorio."""
    import red_densa as rd
    if not str(fuente or "").strip() and os.path.exists(REPO): return REPO
    return rd.obtener(fuente, trabajo, progreso, que="el archivo de cuencas", prefijo="cuencas")


def _capa(ruta):
    import pyogrio
    polis = [str(n) for n, t in pyogrio.list_layers(ruta) if t and "polygon" in str(t).lower()]
    if not polis: raise SystemExit("El archivo de cuencas no tiene ninguna capa de polígonos")
    polis.sort(key=lambda n: -pyogrio.read_info(ruta, layer=n)["features"])
    return polis[0]


_CACHE = {}


def _leer(ruta):
    """(geometrías shapely EPSG:32619, nombres crudos, números) de todas las cuencas; se guarda en memoria por archivo."""
    clave = (ruta, os.path.getmtime(ruta) if os.path.exists(ruta) else 0)
    if clave in _CACHE: return _CACHE[clave]
    import shapely
    import pyogrio
    from pyogrio import raw
    capa = _capa(ruta); info = pyogrio.read_info(ruta, layer=capa)
    meta, _, geom, campos = raw.read(ruta, layer=capa, force_2d=True)
    nombres_campos = [str(f) for f in meta["fields"]]
    bajos = [c.lower() for c in nombres_campos]
    i_nom = next((bajos.index(c) for c in CAMPOS_NOMBRE if c in bajos), None)
    if i_nom is None:
        i_nom = next((k for k, c in enumerate(campos) if c.dtype == object and any(isinstance(v, str) and re.search("[A-Za-z]", v) for v in c)), None)
    nombres = [("" if v is None or str(v).strip().lower() in ("", "none", "null", "nan") else str(v).strip()) for v in campos[i_nom]] \
        if i_nom is not None else [""] * len(geom)
    gs = shapely.from_wkb(geom)
    crs = info.get("crs") or meta.get("crs")
    if crs and str(EPSG) not in str(crs):
        from pyproj import Transformer
        t = Transformer.from_crs(crs, EPSG, always_xy=True)
        gs = shapely.transform(gs, lambda c: np.column_stack(t.transform(c[:, 0], c[:, 1])))
    gs = np.array([shapely.make_valid(g) if g is not None else None for g in gs], dtype=object)
    _CACHE[clave] = (gs, nombres)
    return _CACHE[clave]


def es_rio(nombre):
    n = _norm(nombre)
    return bool(n) and not any(n == p or n.startswith(p + " ") for p in map(_norm, NO_RIO))


def _bonito(n):
    t = str(n).strip().title()
    for p in (" De ", " Del ", " La ", " Las ", " Los ", " El ", " Y "): t = t.replace(p, p.lower())
    return t


def nombre(ruta, clave):
    """Nombre para el título: «Cuenca del río Dulce», «Laguna Oviedo», «Cuenca costera nº 48», «Isla Cabritos»."""
    gs, nombres = _leer(ruta); i = int(clave); n = nombres[i]
    if not n: return f"Cuenca nº {i}"
    if es_rio(n): return "Cuenca del río " + _bonito(re.sub(r"(?i)^r[ií]o\s+", "", n))
    if _norm(n).startswith("cuenca") and sum(1 for m in nombres if _norm(m) == _norm(n)) > 1: return _bonito(n).capitalize() + f" nº {i}"
    return _bonito(n) if not _norm(n).startswith("cuenca") else _bonito(n).capitalize()


def rio(ruta, clave):
    """Nombre del río que da nombre a la cuenca («Río Dulce»), o None si la cuenca no se llama como un río."""
    n = _leer(ruta)[1][int(clave)]
    return "Río " + _bonito(re.sub(r"(?i)^r[ií]o\s+", "", n)) if es_rio(n) else None


def lista(ruta, solo_rios=False):
    """[(etiqueta, clave)] de las cuencas, de la más pequeña a la más grande. clave: su número de fila (texto)."""
    import shapely
    gs, nombres = _leer(ruta)
    filas = [(float(shapely.area(g)) / 1e6, i) for i, g in enumerate(gs) if g is not None and not g.is_empty]
    filas.sort()
    return [(f"{nombre(ruta, i)} · {a:,.0f} km²".replace(",", " "), str(i)) for a, i in filas if not solo_rios or es_rio(nombres[i])]


def mas_pequena(ruta, solo_rios=False):
    l = lista(ruta, solo_rios)
    return l[0][1] if l else None


def limite(ruta, clave):
    """Polígono shapely (EPSG:32619) de la cuenca."""
    gs, _ = _leer(ruta)
    g = gs[int(clave)]
    if g is None or g.is_empty: raise SystemExit(f"La cuenca nº {clave} no tiene geometría")
    return g


def etiqueta(ruta, clave):
    """Texto corto para nombres de archivo y cachés: «cuenca_dulce_24»."""
    n = _leer(ruta)[1][int(clave)]
    return "cuenca_" + (re.sub(r"[^a-z0-9]+", "_", _norm(n)).strip("_") + "_" if n else "") + str(int(clave))


def provincias(geom, minimo=1.0):
    """[(provincia, % del área de la cuenca)] de las provincias (IGN) que cubre la cuenca, de mayor a menor, sin las de menos de `minimo` %.
    Si una parte queda fuera de las provincias (Haití o el mar), se añade («fuera de RD», %) cuando pasa del 2 %."""
    import shapely
    from shapely.ops import unary_union
    from pyogrio import raw
    import relieve as rl
    meta, _, g, campos = raw.read(rl.LIMITES, force_2d=True, bbox=tuple(geom.bounds))
    col = campos[list(meta["fields"]).index(rl.CAMPO)]
    por = {}
    for w, v in zip(g, col):
        if w is None: continue
        p = shapely.make_valid(shapely.from_wkb(w))
        a = p.intersection(geom).area if p.intersects(geom) else 0.0
        if a > 0: por[str(v)] = por.get(str(v), 0.0) + a
    total = geom.area or 1.0
    filas = sorted(((rl.bonito(k), 100.0 * a / total) for k, a in por.items()), key=lambda t: -t[1])
    fuera = 100.0 - sum(p for _, p in filas)
    filas = [(k, p) for k, p in filas if p >= minimo]
    if fuera > 2.0: filas.append(("fuera de RD", fuera))
    return filas


def texto_provincias(filas):
    """«Cubre La Romana (82 %) · El Seibo (18 %)» o «En la provincia de La Romana»."""
    if not filas: return ""
    if len(filas) == 1 and filas[0][0] != "fuera de RD": return f"En la provincia de {filas[0][0]}"
    pc = lambda p: "<1" if p < 1 else f"{p:.0f}"
    return ("Provincias: " if len(filas) > 1 else "") + " · ".join(f"{k} ({pc(p)} %)" for k, p in filas)
