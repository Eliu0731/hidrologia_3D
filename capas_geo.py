"""Capas opcionales (datos): picos, montañas (cordilleras/sierras con nombre), pueblos, ríos y huella
construida. Cada función es independiente y nunca interrumpe el mapa si falla (sin red, sin datos para esa provincia…):
devuelve una lista/máscara vacía y el mapa sigue sin esa capa. El dibujo sobre la imagen está en capas_cobertura.py.

Picos/montañas/pueblos: GeoNames (DO.txt, se descarga una vez y se cachea en `carpeta_datos`).
Ríos: OpenStreetMap (Overpass), `waterway=river`.
Huella construida: Overture Maps (edificios); si falla, OpenStreetMap (Overpass) de respaldo.
"""
import io, os, csv, math, pickle, zipfile
import numpy as np
import httpx
from pyproj import Transformer

UTM = 32619
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]


# ------------------------------------------------------------------ GeoNames: pueblos, picos, montañas
def _geonames(carpeta_datos):
    f = os.path.join(carpeta_datos, "DO.txt")
    if not os.path.exists(f):
        try:
            z = zipfile.ZipFile(io.BytesIO(httpx.get("https://download.geonames.org/export/dump/DO.zip", timeout=120, follow_redirects=True).content))
            os.makedirs(carpeta_datos, exist_ok=True); open(f, "wb").write(z.read("DO.txt"))
        except Exception as e:
            print("  (GeoNames no disponible, sin pueblos/picos/montañas:", repr(e)[:90], ")"); return []
    return [r for r in csv.reader(open(f, encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE) if len(r) > 16]


def _a_utm(gn_rows):
    """(nombre, fcode, poblacion, elevacion_o_None, x, y) en EPSG:32619, para cada fila de GeoNames dada."""
    if not gn_rows: return []
    T = Transformer.from_crs(4326, UTM, always_xy=True)
    lon = [float(r[5]) for r in gn_rows]; lat = [float(r[4]) for r in gn_rows]
    xs, ys = T.transform(lon, lat); out = []
    for r, x, y in zip(gn_rows, xs, ys):
        elev = None
        for idx in (15, 16):
            try:
                v = int(r[idx])
                if v: elev = v; break
            except (ValueError, IndexError): pass
        out.append((r[1], r[7], int(r[14] or 0), elev, x, y))
    return out


def _min_sep(cands, geom, n, sep_m):
    """De `cands` (ordenados del mejor al peor), hasta n puntos dentro de `geom` separados al menos `sep_m` entre sí."""
    sel = []
    for c in cands:
        x, y = c[4], c[5]
        if not geom.contains(_punto(x, y)): continue
        if all(math.hypot(x - s[4], y - s[5]) > sep_m for s in sel): sel.append(c)
        if len(sel) >= n: break
    return sel


def _punto(x, y):
    from shapely.geometry import Point
    return Point(x, y)


def pueblos(geom, carpeta_datos, n=6):
    """Hasta n poblados (nombre, poblacion, x, y) dentro de geom, los de más población primero (GeoNames fcode 'P')."""
    try:
        gn = _a_utm([r for r in _geonames(carpeta_datos) if r[6] == "P"])
        gn.sort(key=lambda c: (not c[1].startswith("PPLA"), -c[2]))
        sep = 15000 if n <= 4 else 9000 if n <= 8 else 5000
        return [(c[0], c[2], c[4], c[5]) for c in _min_sep(gn, geom, n, sep)]
    except Exception as e:
        print("  (pueblos no disponibles:", repr(e)[:90], ")"); return []


# Picos de GeoNames con otro nombre oficial: nombre en GeoNames -> (nombre que sale en el mapa, latitud y longitud de la cumbre en el DEM).
PICOS_CORREGIDOS = {
    "Monte Siete Picos": ("Loma Siete Picos", 18.73575, -70.16419),          # la más alta de la Sierra de Yamasá (Decreto 659-21); cumbre en Terrarium
}


def cimas(geom, carpeta_datos, n=4, altura=None):
    """Hasta n picos (nombre, altitud_o_None, x, y) dentro de geom (GeoNames 'PK'/'MT'/'HLL'), los más altos primero.
    De GeoNames salen solo el nombre y la posición. altura(x, y) -> metros o None: la altitud se lee del DEM del mapa (la cumbre a menos de 1 km
    del punto, y el triángulo se pone en esa cumbre); sin DEM no se rotula altitud, nunca se usa la de GeoNames."""
    try:
        gn = _a_utm([r for r in _geonames(carpeta_datos) if r[7] in ("PK", "MT", "HLL")])
        T = Transformer.from_crs(4326, UTM, always_xy=True); arr = []
        for c in gn:
            nom, x, y = c[0], c[4], c[5]
            if nom in PICOS_CORREGIDOS:                                       # nombre oficial y cumbre conocida
                nom, la, lo = PICOS_CORREGIDOS[nom]; x, y = T.transform(lo, la)
            z = None
            if altura is not None:
                cu = altura.cumbre(x, y) if hasattr(altura, "cumbre") else None
                if cu: z, x, y = cu                                           # el triángulo va en la cumbre del DEM
                else: z = altura(x, y)
            arr.append((nom, c[1], c[2], z, x, y))
        gn = arr
        nombres = {v[0] for v in PICOS_CORREGIDOS.values()}
        gn.sort(key=lambda c: (c[0] not in nombres, -(c[3] or 0)))          # los corregidos primero, luego los más altos
        # la cumbre puede caer justo en el borde (una divisoria): se acepta hasta 300 m fuera del límite; los picos que van a dar
        # a la misma cumbre (o a menos de 6 km) se quedan en uno solo
        return [(c[0], c[3], c[4], c[5]) for c in _min_sep(gn, geom.buffer(300), n, 6000)]
    except Exception as e:
        print("  (picos no disponibles:", repr(e)[:90], ")"); return []


def montanas(geom, carpeta_datos, n=3):
    """Hasta n cordilleras/sierras con nombre (nombre, x, y) dentro de geom (GeoNames 'MTS')."""
    try:
        gn = _a_utm([r for r in _geonames(carpeta_datos) if r[7] == "MTS"])
        gn.sort(key=lambda c: -c[2])                                                  # sin altitud propia: por "población" asociada (desempate estable)
        return [(c[0], c[4], c[5]) for c in _min_sep(gn, geom, n, 12000)]
    except Exception as e:
        print("  (montañas no disponibles:", repr(e)[:90], ")"); return []


def _recortar_lineas(lineas, geom):
    """Recorta cada línea (array Nx2) al polígono de la provincia; una línea puede partirse en varios tramos."""
    from shapely.geometry import LineString
    from shapely import get_parts
    out = []
    for ln in lineas:
        if len(ln) < 2: continue
        rec = LineString(ln).intersection(geom)
        partes = get_parts(rec) if rec.geom_type.startswith("Multi") or rec.geom_type == "GeometryCollection" else [rec]
        for p in partes:
            if p.geom_type == "LineString" and len(p.coords) >= 2: out.append(np.array(p.coords))
    return out


# ------------------------------------------------------------------ ríos (OpenStreetMap)
def rios(geom, carpeta_datos, etiqueta):
    """Líneas (array Nx2 en EPSG:32619) de los ríos (`waterway=river`) que cruzan geom. Se cachean por provincia."""
    cache = os.path.join(carpeta_datos, f"rios_{etiqueta}.pkl".replace(" ", "_"))
    try:
        if os.path.exists(cache): lineas = pickle.load(open(cache, "rb"))
        else:
            s, w, n, e = geom.bounds[1], geom.bounds[0], geom.bounds[3], geom.bounds[2]
            T = Transformer.from_crs(UTM, 4326, always_xy=True)
            (w, s), (e, n) = T.transform([w, e], [s, n])
            q = '[out:json][timeout:180];way["waterway"="river"](%.5f,%.5f,%.5f,%.5f);out geom;' % (s, w, n, e)
            d, ok = None, False
            for url in OVERPASS:
                try:
                    r = httpx.post(url, data={"data": q}, timeout=240, headers={"User-Agent": "mapa-geologia/1.0"}); r.raise_for_status(); d = r.json(); ok = True; break
                except Exception as ex:
                    print(f"    (Overpass {url.split('/')[2]}: {type(ex).__name__})")
            if not ok: raise RuntimeError("Overpass no respondió")
            Ti = Transformer.from_crs(4326, UTM, always_xy=True); lineas = []
            for el in d.get("elements", []):
                if el.get("type") != "way" or len(el.get("geometry", [])) < 2: continue
                lon = [p["lon"] for p in el["geometry"]]; lat = [p["lat"] for p in el["geometry"]]
                x, y = Ti.transform(lon, lat); lineas.append(np.column_stack([x, y]))
            os.makedirs(carpeta_datos, exist_ok=True); pickle.dump(lineas, open(cache, "wb"))
        return _recortar_lineas(lineas, geom)
    except Exception as e:
        print("  (ríos no disponibles:", repr(e)[:90], ")"); return []


# ------------------------------------------------------------------ huella construida (Overture Maps / OpenStreetMap)
def _version_overture():
    import re
    r = httpx.get("https://overturemaps-us-west-2.s3.amazonaws.com/?list-type=2&prefix=release/&delimiter=/", timeout=60); r.raise_for_status()
    v = sorted(re.findall(r"<Prefix>release/([^/<]+)/</Prefix>", r.text))
    if not v: raise RuntimeError("sin versiones de Overture")
    return v[-1]


def _edificios_overture(w, s, e, n):
    import duckdb, shapely
    ver = _version_overture(); con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial; SET s3_region='us-west-2';")
    ruta = f"s3://overturemaps-us-west-2/release/{ver}/theme=buildings/type=building/*"
    filas = con.execute(f"SELECT ST_AsWKB(geometry) FROM read_parquet('{ruta}', hive_partitioning=1) "
                        f"WHERE bbox.xmin<={e} AND bbox.xmax>={w} AND bbox.ymin<={n} AND bbox.ymax>={s}").fetchall()
    g = shapely.from_wkb([bytes(f[0]) for f in filas]); partes = shapely.get_parts(g)
    polis = [p for p in partes if p.geom_type == "Polygon"]
    return polis, f"Overture Maps {ver}"


def _edificios_osm(w, s, e, n):
    """Respaldo: edificios de OpenStreetMap vía Overpass, en teselas (una provincia es mucho área para una sola consulta)."""
    from shapely.geometry import Polygon
    polis = []; xs = np.linspace(w, e, 5); ys = np.linspace(s, n, 5)
    for i in range(4):
        for j in range(4):
            bb = f"{ys[j]:.5f},{xs[i]:.5f},{ys[j + 1]:.5f},{xs[i + 1]:.5f}"; q = '[out:json][timeout:180];way["building"](%s);out geom;' % bb; ok = False
            for url in OVERPASS:
                try:
                    r = httpx.post(url, data={"data": q}, timeout=300, headers={"User-Agent": "mapa-geologia/1.0"}); r.raise_for_status(); d = r.json()
                    for el in d.get("elements", []):
                        pts = el.get("geometry", [])
                        if el.get("type") == "way" and len(pts) >= 4: polis.append(Polygon([(p["lon"], p["lat"]) for p in pts]))
                    ok = True; break
                except Exception as ex:
                    print(f"    (Overpass {url.split('/')[2]}: {type(ex).__name__})")
            if not ok: raise RuntimeError("Overpass no respondió")
    return polis, "OpenStreetMap (Overpass)"


def edificios(geom, carpeta_datos, etiqueta):
    """Edificios (lista de polígonos shapely en EPSG:32619, solo los de el recuadro de `geom`) y el nombre de la fuente.
    Overture Maps y, si falla, OpenStreetMap. Se cachea por provincia en `carpeta_datos`. Devuelve ([], None) si no hay datos."""
    import shapely
    try:
        cache = os.path.join(carpeta_datos, f"edificios_{etiqueta}.pkl".replace(" ", "_"))
        if os.path.exists(cache):
            polis, fuente = pickle.load(open(cache, "rb"))
        else:
            T = Transformer.from_crs(UTM, 4326, always_xy=True)
            x0, y0, x1, y1 = geom.bounds; (w, e), (s, n) = T.transform([x0, x1], [y0, y1])
            print("  huella construida: leyendo edificios…")
            try: polis, fuente = _edificios_overture(w, s, e, n)
            except Exception as ex:
                print(f"    (Overture no disponible: {repr(ex)[:90]}; pruebo OpenStreetMap)"); polis, fuente = _edificios_osm(w, s, e, n)
            os.makedirs(carpeta_datos, exist_ok=True); pickle.dump((polis, fuente), open(cache, "wb"))
        if not len(polis): return [], None
        if abs(polis[0].bounds[0]) <= 180:                                            # vienen en lon/lat: reproyectar a UTM de una vez (vectorizado)
            Ti = Transformer.from_crs(4326, UTM, always_xy=True)
            polis = list(shapely.transform(np.array(polis, dtype=object), lambda c: np.column_stack(Ti.transform(c[:, 0], c[:, 1]))))
        return polis, fuente
    except Exception as e:
        print("  (edificios no disponibles:", repr(e)[:140], ")"); return [], None


def construida(geom, carpeta_datos, etiqueta, ancho=2200):
    """Máscara booleana (alto, ancho) de la huella de edificios sobre el recuadro de `geom` (EPSG:32619), más (x0, y1, cs) para
    dibujarla con imshow. None si no hay datos."""
    try:
        polis, fuente = edificios(geom, carpeta_datos, etiqueta)
        if not polis: print("  (huella construida: no hay edificios en esta provincia)"); return None
        from rasterio.features import rasterize
        from rasterio.transform import from_origin
        x0, y0, x1, y1 = geom.bounds; cs = (x1 - x0) / ancho; Wp = ancho; Hp = max(1, int(round((y1 - y0) / cs)))
        tr = from_origin(x0, y1, cs, cs)
        mask = rasterize([(p, 1) for p in polis if p.is_valid and not p.is_empty], out_shape=(Hp, Wp), transform=tr, dtype=np.uint8, all_touched=True)
        dentro = rasterize([(geom, 1)], out_shape=(Hp, Wp), transform=tr, dtype=np.uint8, all_touched=True)      # solo lo que cae dentro de la provincia
        mask = mask & dentro
        print(f"  huella construida: {len(polis)} edificios · {fuente}")
        return (mask.astype(bool), x0, y1, cs)
    except Exception as e:
        print("  (huella construida no disponible:", repr(e)[:140], ")"); return None
