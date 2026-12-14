"""Nombre del río principal de una provincia.

Orden de búsqueda:
  1. el campo de nombre de la propia red (si la red densa lo trae);
  2. OpenStreetMap: el cauce con nombre (waterway=river/stream) que más se superpone con el río principal;
  3. GeoNames: el punto de cauce (STM) más aguas abajo cerca del río principal (GeoNames marca cada río en su desembocadura).
Si nada sirve, devuelve None y el título dice «del río principal». El panel deja escribirlo a mano.
"""
import os, pickle, unicodedata
import numpy as np

UTM = "EPSG:32619"
_FALLOS = set()                       # consultas a Overpass que ya fallaron en esta sesión (para no repetirlas con cada río)
TIPOS = {"rio": ("del", "río"), "arroyo": ("del", "arroyo"), "canada": ("de la", "cañada"), "riachuelo": ("del", "riachuelo"),
         "quebrada": ("de la", "quebrada"), "canal": ("del", "canal"), "cano": ("del", "caño")}


def _llano(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s).lower()) if unicodedata.category(c) != "Mn").strip()


def partes(nombre):
    """('del', 'río', 'Ocoa') a partir de «Río Ocoa», «rio ocoa», «Arroyo Hondo», «Ocoa»…"""
    nombre = " ".join(str(nombre).split())
    pal = nombre.split(" ", 1)
    t = _llano(pal[0])
    if t in TIPOS and len(pal) > 1:
        art, tipo = TIPOS[t]; resto = pal[1]
    else:
        art, tipo, resto = "del", "río", nombre
    return art, tipo, resto[:1].upper() + resto[1:]


def titulo(nombre):
    """«del río Ocoa» / «del arroyo Hondo» / «de la cañada Seca»; sin nombre, «del río principal»."""
    if not nombre: return "del río principal"
    art, tipo, resto = partes(nombre)
    return f"{art} {tipo} {resto}"


def bonito(nombre):
    """«Río Ocoa» (con el tipo en mayúscula), para tablas y capas."""
    if not nombre: return None
    _, tipo, resto = partes(nombre)
    return f"{tipo[:1].upper() + tipo[1:]} {resto}"


def _clave(nombre):
    _, tipo, resto = partes(nombre)
    return _llano(f"{tipo} {resto}")


# ------------------------------------------------------------------ OpenStreetMap
def _osm(geom, carpeta_datos, etiqueta):
    """[(nombre, Nx2 en UTM)] de los cauces con nombre de OSM en la caja de la provincia. Se cachea por provincia."""
    import httpx
    from pyproj import Transformer
    from capas_geo import OVERPASS
    cache = os.path.join(carpeta_datos, f"cauces_nombre_{etiqueta}.pkl".replace(" ", "_"))
    if os.path.exists(cache): return pickle.load(open(cache, "rb"))
    if cache in _FALLOS: raise RuntimeError("Overpass no respondió (antes en esta sesión)")
    w, s, e, n = geom.bounds
    T = Transformer.from_crs(UTM, 4326, always_xy=True); (w, s), (e, n) = T.transform([w, e], [s, n])
    q = ('[out:json][timeout:180];way["waterway"~"^(river|stream|canal)$"]["name"](%.5f,%.5f,%.5f,%.5f);out tags geom;'
         % (s, w, n, e))
    d = None
    for url in OVERPASS:
        try:
            r = httpx.post(url, data={"data": q}, timeout=240, headers={"User-Agent": "hidrologia-3d/1.0"}); r.raise_for_status(); d = r.json(); break
        except Exception as ex:
            print(f"    (Overpass {url.split('/')[2]}: {type(ex).__name__})")
    if d is None: _FALLOS.add(cache); raise RuntimeError("Overpass no respondió")
    Ti = Transformer.from_crs(4326, UTM, always_xy=True); out = []
    for el in d.get("elements", []):
        nom = (el.get("tags") or {}).get("name")
        g = el.get("geometry") or []
        if not nom or len(g) < 2: continue
        x, y = Ti.transform([p["lon"] for p in g], [p["lat"] for p in g]); out.append((nom, np.column_stack([x, y])))
    os.makedirs(carpeta_datos, exist_ok=True); pickle.dump(out, open(cache, "wb"))
    return out


def por_osm(linea, cauces, banda=250.0):
    """Nombre del cauce con nombre que más recorre a lo largo del río principal (dentro de una banda de `banda` m)."""
    import shapely
    if not cauces: return None
    ln = shapely.LineString(linea); L = ln.length; zona = ln.buffer(banda)
    suma, visto = {}, {}
    for nom, xy in cauces:
        g = shapely.LineString(xy)
        if not g.intersects(zona): continue
        k = _clave(nom); suma[k] = suma.get(k, 0.0) + g.intersection(zona).length; visto.setdefault(k, nom)
    if not suma: return None
    k = max(suma, key=suma.get)
    return visto[k] if suma[k] >= min(2000.0, 0.15 * L) else None


# ------------------------------------------------------------------ GeoNames
def _geonames_cauces(carpeta_datos):
    """[(nombre, x, y)] de los cauces (clase H, código STM…) de GeoNames, en UTM."""
    from capas_geo import _geonames, _a_utm
    filas = [r for r in _geonames(carpeta_datos) if r[6] == "H" and r[7].startswith("STM")]
    return [(t[0], t[4], t[5]) for t in _a_utm(filas)]


def por_geonames(linea, puntos, cerca=1500.0, boca=6000.0):
    """GeoNames pone cada río en su desembocadura: se elige el punto de cauce más aguas abajo cerca del río principal
    (o cerca de su salida de la provincia), dando prioridad a los «Río …» sobre arroyos y cañadas."""
    import shapely
    if not puntos: return None
    ln = shapely.LineString(linea); L = max(ln.length, 1.0); fin = shapely.Point(linea[-1])
    mejor, nota = None, -1.0
    for nom, x, y in puntos:
        p = shapely.Point(x, y); d = ln.distance(p)
        if d > cerca and p.distance(fin) > boca: continue
        s = min(1.0, ln.project(p) / L) + (0.5 if partes(nom)[1] == "río" else 0.0) - 0.2 * min(1.0, d / boca)
        if s > nota: mejor, nota = nom, s
    return mejor


def nombrar(linea, geom, carpeta_datos="datos_capas", etiqueta="provincia", de_la_red=None, geonames=True, avisar=True):
    """Nombre del río (como «Río Ocoa») o None. Prueba la red, luego OSM y luego GeoNames (geonames=False: solo red y OSM,
    para los afluentes, porque el punto de GeoNames de un río está en su desembocadura y confundiría a un afluente con otro)."""
    if linea is None or len(linea) < 2: return None
    if de_la_red: return bonito(de_la_red)
    try:
        n = por_osm(linea, _osm(geom, carpeta_datos, etiqueta))
        if n:
            if avisar: print(f"  nombre del río principal (OpenStreetMap): {bonito(n)}")
            return bonito(n)
    except Exception as e:
        if avisar: print("  (OpenStreetMap no disponible para el nombre del río:", repr(e)[:90], ")")
    if not geonames: return None
    try:
        n = por_geonames(linea, _geonames_cauces(carpeta_datos))
        if n: print(f"  nombre del río principal (GeoNames): {bonito(n)}"); return bonito(n)
    except Exception as e:
        print("  (GeoNames no disponible para el nombre del río:", repr(e)[:90], ")")
    print("  (no encontré el nombre del río principal; puedes escribirlo en el panel)")
    return None
