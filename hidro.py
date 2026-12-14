"""Ríos y lagos de los mapas hidrológicos: HydroRIVERS y HydroLAKES (HydroSHEDS), como en el mapa de Milos Popovic,
con dos respaldos que no dependen de HydroSHEDS: una red de ríos derivada del relieve y los lagos de OpenStreetMap.

    import hidro
    rios, fuente_rios = hidro.rios(geom)          # [(línea Nx2 en EPSG:32619, caudal m³/s, área km²)], "hydrorivers" | "dem"
    lagos, fuente_lagos = hidro.lagos(geom)       # [polígono shapely en EPSG:32619], "hydrolakes" | "osm"

Los datos de HydroSHEDS se bajan una vez por sesión (los zip oficiales de HydroRIVERS para Norteamérica y el Caribe, ~200 MB, y de
HydroLAKES, ~800 MB), se recortan a La Española y se guardan en `trabajo_hidro/` como GeoPackage pequeños; después cada provincia
sale de ahí al instante. Si ya existen en `datos/` del repositorio, no se baja nada.
Si HydroSHEDS no responde, los ríos salen de `datos/rios_dem_espanola.gpkg` (red trazada sobre el relieve SRTM de toda la isla, con su
área de cuenca y un caudal estimado) y los lagos de OpenStreetMap. El mapa lo dice en los créditos.
"""
import os, sys, math, pickle
import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, "herramientas"))
DATOS = os.path.join(AQUI, "datos")
EPSG = 32619
RIOS_HS = "hydrorivers_espanola.gpkg"
LAGOS_HS = "hydrolakes_espanola.gpkg"
RIOS_DEM = os.path.join(DATOS, "rios_dem_espanola.gpkg")
ESCORRENTIA = 0.02            # m³/s por km² de cuenca (≈ 20 L/s/km², media de RD) para estimar el caudal de la red derivada del relieve
CREDITOS = {"hydrorivers": "ríos: HydroSHEDS HydroRIVERS", "dem": "ríos: derivados del relieve (SRTM)",
            "hydrolakes": "lagos: HydroSHEDS HydroLAKES", "osm": "lagos: OpenStreetMap", "densa": "ríos: red densa propia, orden de Strahler"}


def _buscar(nombre, trabajo):
    for c in (os.path.join(DATOS, nombre), os.path.join(trabajo, nombre)):
        if os.path.exists(c) and os.path.getsize(c) > 0: return c
    return None


def _hydrosheds(nombre, trabajo, P):
    """Ruta del recorte de HydroSHEDS para La Española; si no existe, lo prepara (descarga + recorte). None si no se pudo."""
    f = _buscar(nombre, trabajo)
    if f: return f
    try:
        import preparar_hidrosheds as ph
        url, campos, capa = ((ph.URL_RIOS, ph.CAMPOS_RIOS, "rios") if nombre == RIOS_HS else (ph.URL_LAGOS, ph.CAMPOS_LAGOS, "lagos"))
        P(None, f"Descargando {'HydroRIVERS (~200 MB)' if capa == 'rios' else 'HydroLAKES (~800 MB)'} una sola vez por sesión…")
        zf = ph.bajar(url, trabajo)
        os.makedirs(trabajo, exist_ok=True)
        f = ph.recortar(zf, campos, os.path.join(trabajo, nombre), capa)
        try: os.remove(zf)                                    # el recorte basta; libera el disco de Colab
        except OSError: pass
        return f
    except Exception as e:
        print(f"  AVISO: no se pudo obtener {nombre.split('_')[0]} de HydroSHEDS ({repr(e)[:120]}); se usa el respaldo")
        return None


def _leer(ruta, geom, campos):
    """Geometrías (shapely, EPSG:32619) y columnas del GeoPackage (EPSG:4326) que tocan la caja de `geom`."""
    import shapely
    from pyogrio.raw import read
    from pyproj import Transformer
    t = Transformer.from_crs(EPSG, 4326, always_xy=True)
    x0, y0, x1, y1 = geom.bounds
    lo, la = t.transform([x0, x1, x0, x1], [y0, y0, y1, y1])
    meta, _, g, cols = read(ruta, bbox=(min(lo) - 0.01, min(la) - 0.01, max(lo) + 0.01, max(la) + 0.01), columns=campos)
    if g is None or not len(g): return [], {}
    geoms = shapely.from_wkb(g)
    tu = Transformer.from_crs(4326, EPSG, always_xy=True)
    geoms = shapely.transform(geoms, lambda c: np.column_stack(tu.transform(c[:, 0], c[:, 1])))
    return list(geoms), {k: v for k, v in zip(meta["fields"], cols)}


def _partir_lineas(geoms, *atributos):
    """Líneas sueltas (arrays Nx2) a partir de geometrías recortadas, repitiendo los atributos de cada una."""
    import shapely
    out = []
    for g, *a in zip(geoms, *atributos):
        if g is None or g.is_empty: continue
        for p in shapely.get_parts(g):
            if p.geom_type == "LineString" and len(p.coords) >= 2: out.append((np.asarray(p.coords)[:, :2], *a))
            elif p.geom_type == "MultiLineString":
                out += [(np.asarray(q.coords)[:, :2], *a) for q in p.geoms if len(q.coords) >= 2]
    return out


def chaikin(c, n=2):
    """Suaviza una línea (Nx2) con n pasadas de Chaikin, conservando los extremos (los ríos de 15″ de HydroRIVERS son angulosos)."""
    for _ in range(n):
        if len(c) < 3: break
        q = 0.75 * c[:-1] + 0.25 * c[1:]; r = 0.25 * c[:-1] + 0.75 * c[1:]
        c = np.vstack([c[:1], np.column_stack([q, r]).reshape(-1, 2), c[-1:]])
    return c


def rios(geom, fuente="hydrorivers", trabajo="trabajo_hidro", progreso=None, recortar=True):
    """Tramos de río que cruzan la provincia: [(línea Nx2 EPSG:32619, caudal medio m³/s, área de cuenca km²)] y la fuente usada.
    fuente: "hydrorivers" (HydroSHEDS, caudal medio de su modelo, como Milos) o "dem" (red trazada sobre el relieve, caudal estimado)."""
    import shapely
    P = progreso or (lambda f, t="": None)
    zona = geom if recortar else shapely.box(*geom.bounds)
    if fuente != "dem":
        f = _hydrosheds(RIOS_HS, trabajo, P)
        if f:
            g, c = _leer(f, geom, ["DIS_AV_CMS", "UPLAND_SKM", "ORD_FLOW"])
            if g:
                g = shapely.intersection(np.array(g, dtype=object), zona)
                return _partir_lineas(g, c["DIS_AV_CMS"].astype(float), c["UPLAND_SKM"].astype(float)), "hydrorivers"
            print("  AVISO: HydroRIVERS no tiene ríos en esta zona; se usa la red derivada del relieve")
    if not os.path.exists(RIOS_DEM):
        P(None, "Trazando la red de ríos sobre el relieve de la isla (una sola vez, ~2 min)…"); red_desde_dem()
    g, c = _leer(RIOS_DEM, geom, ["UPLAND_SKM"])
    if not g: return [], "dem"
    area = c["UPLAND_SKM"].astype(float)
    g = shapely.intersection(np.array(g, dtype=object), zona)
    return _partir_lineas(g, area * ESCORRENTIA, area), "dem"


def _lagos_osm(geom, trabajo, etiqueta, min_ha=5):
    """Lagos, lagunas y embalses de OpenStreetMap (Overpass) en la provincia, de al menos `min_ha` hectáreas."""
    import httpx, shapely
    from shapely.geometry import Polygon
    from shapely.ops import polygonize, unary_union
    from pyproj import Transformer
    import capas_geo as cg
    cache = os.path.join(trabajo, f"lagos_osm_{etiqueta}.pkl")
    if os.path.exists(cache): return pickle.load(open(cache, "rb"))
    t = Transformer.from_crs(EPSG, 4326, always_xy=True); ti = Transformer.from_crs(4326, EPSG, always_xy=True)
    x0, y0, x1, y1 = geom.bounds; (w, e), (s, n) = t.transform([x0, x1], [y0, y1])
    q = (f'[out:json][timeout:180];(way["natural"="water"]({s:.5f},{w:.5f},{n:.5f},{e:.5f});'
         f'relation["natural"="water"]({s:.5f},{w:.5f},{n:.5f},{e:.5f});way["landuse"="reservoir"]({s:.5f},{w:.5f},{n:.5f},{e:.5f}););out geom;')
    d = None
    for url in cg.OVERPASS:
        try:
            r = httpx.post(url, data={"data": q}, timeout=240, headers={"User-Agent": "hidrologia_3d/1.0"}); r.raise_for_status(); d = r.json(); break
        except Exception as ex:
            print(f"    (Overpass {url.split('/')[2]}: {type(ex).__name__})")
    if d is None: raise RuntimeError("Overpass no respondió")
    polis = []
    a_utm = lambda pts: np.column_stack(ti.transform([p["lon"] for p in pts], [p["lat"] for p in pts]))
    for el in d.get("elements", []):
        tags = el.get("tags", {})
        if tags.get("water") in ("river", "canal", "stream", "ditch", "wastewater", "drain") or tags.get("waterway"): continue
        try:
            if el["type"] == "way" and len(el.get("geometry", [])) >= 4:
                polis.append(Polygon(a_utm(el["geometry"])))
            elif el["type"] == "relation":
                ext = [a_utm(m["geometry"]) for m in el.get("members", []) if m.get("role") == "outer" and len(m.get("geometry", [])) >= 2]
                inn = [a_utm(m["geometry"]) for m in el.get("members", []) if m.get("role") == "inner" and len(m.get("geometry", [])) >= 2]
                if ext:
                    pe = unary_union(list(polygonize(shapely.MultiLineString(ext))))
                    if inn: pe = pe.difference(unary_union(list(polygonize(shapely.MultiLineString(inn)))))
                    polis.append(pe)
        except Exception:
            continue
    polis = [shapely.make_valid(p) for p in polis if p.area >= min_ha * 1e4]
    os.makedirs(trabajo, exist_ok=True); pickle.dump(polis, open(cache, "wb"))
    return polis


def lagos(geom, fuente="hydrolakes", trabajo="trabajo_hidro", etiqueta="prov", progreso=None, recortar=True):
    """Lagos y embalses de la provincia: [polígono shapely EPSG:32619] y la fuente usada ("hydrolakes" u "osm")."""
    import shapely
    P = progreso or (lambda f, t="": None)
    zona = geom if recortar else shapely.box(*geom.bounds)
    if fuente != "osm":
        f = _hydrosheds(LAGOS_HS, trabajo, P)
        if f:
            g, _ = _leer(f, geom, ["Lake_area"])
            g = [shapely.intersection(shapely.make_valid(p), zona) for p in g]
            return [p for p in g if not p.is_empty and p.area > 0], "hydrolakes"
    try:
        g = [shapely.intersection(p, zona) for p in _lagos_osm(geom, trabajo, etiqueta)]
        return [p for p in g if not p.is_empty and p.area > 0], "osm"
    except Exception as e:
        print("  (lagos no disponibles:", repr(e)[:100], ")"); return [], "osm"


# ------------------------------------------------------------------ red de ríos derivada del relieve (respaldo)
CAJA_ISLA = (-74.55, 17.40, -68.25, 20.05)


def dem_isla(res=90, z=11, trabajo="trabajo_hidro"):
    """Relieve AWS Terrarium (SRTM) de toda La Española en EPSG:32619 a `res` m, en caché. Devuelve (alturas, X0, Y1)."""
    from rasterio.transform import from_origin
    from rasterio.warp import reproject, Resampling
    from pyproj import Transformer
    import relieve as rl
    t = Transformer.from_crs(4326, EPSG, always_xy=True)
    xs, ys = t.transform([CAJA_ISLA[0], CAJA_ISLA[2], CAJA_ISLA[0], CAJA_ISLA[2]], [CAJA_ISLA[1], CAJA_ISLA[1], CAJA_ISLA[3], CAJA_ISLA[3]])
    X0, X1 = math.floor(min(xs) / res) * res, math.ceil(max(xs) / res) * res; Y0, Y1 = math.floor(min(ys) / res) * res, math.ceil(max(ys) / res) * res
    W, H = int((X1 - X0) / res), int((Y1 - Y0) / res); tf = from_origin(X0, Y1, res, res)
    cache = os.path.join(trabajo, f"isla_dem_{res}m.npy"); os.makedirs(trabajo, exist_ok=True)
    if os.path.exists(cache): return np.load(cache), X0, Y1
    print(f"relieve de la isla: Terrarium z{z} -> rejilla {W}×{H} a {res} m", flush=True)
    mos, tf_m = rl._terrarium(CAJA_ISLA, z)
    dem = np.full((H, W), np.nan, np.float32)
    reproject(mos, dem, src_transform=tf_m, src_crs="EPSG:3857", dst_transform=tf, dst_crs=f"EPSG:{EPSG}", resampling=Resampling.average, dst_nodata=np.nan)
    del mos; np.save(cache, dem)
    return dem, X0, Y1


def red_desde_dem(salida=RIOS_DEM, res=90, umbral_km2=2.0, z=11, trabajo="trabajo_hidro"):
    """Traza la red de ríos de toda La Española sobre el relieve AWS Terrarium (SRTM): relleno de depresiones, direcciones D8 y área
    acumulada (pysheds), y tramos con al menos `umbral_km2` de cuenca (más denso que HydroRIVERS, que empieza en 10 km²). Se hace para toda la isla
    para que cada río tenga el área de su cuenca completa aunque nazca en otra provincia. Escribe un GeoPackage (EPSG:4326, campo UPLAND_SKM)."""
    import shapely
    from scipy import ndimage as ndi
    from rasterio.transform import from_origin
    from rasterio.warp import reproject, Resampling
    from pyogrio.raw import write
    from pyproj import Transformer
    import relieve as rl
    try:
        from pysheds.sgrid import sGrid as Grid
        from pysheds.sview import Raster, ViewFinder
    except ImportError:
        import subprocess
        subprocess.run([sys.executable, "-m", "pip", "-q", "install", "pysheds"], check=True)
        from pysheds.sgrid import sGrid as Grid
        from pysheds.sview import Raster, ViewFinder
    if not hasattr(np, "in1d"): np.in1d = lambda a, b, **kw: np.isin(np.ravel(a), b, **kw)   # pysheds aún usa np.in1d (quitado en NumPy 2.4)
    dem, X0, Y1 = dem_isla(res, z, trabajo); H, W = dem.shape; tf = from_origin(X0, Y1, res, res)
    # mar = lo que está a 0 m o menos y toca el borde (el lago Enriquillo, bajo el nivel del mar, queda como tierra)
    bajo = ~(dem > 0.5); lab, _ = ndi.label(bajo)
    borde = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])); borde = borde[borde > 0]
    mar = np.isin(lab, borde)
    mar = ndi.binary_opening(mar, iterations=1) | (np.isnan(dem))
    nodata = -9999.0
    d = np.where(mar, nodata, np.nan_to_num(dem, nan=nodata)).astype(np.float64)
    print(f"tierra: {(~mar).sum() / 1e6:.1f} M celdas; rellenando depresiones y calculando el área acumulada…", flush=True)
    import pyproj
    vf = ViewFinder(affine=tf, shape=d.shape, crs=pyproj.Proj(f"EPSG:{EPSG}"), nodata=nodata)
    r = Raster(d, viewfinder=vf); g = Grid.from_raster(r)
    r = g.fill_pits(r); r = g.fill_depressions(r)
    # depresiones profundas rellenadas (lago Enriquillo, Étang Saumâtre): los ríos terminan en su orilla, no cruzan el lago en línea recta
    hondo = (np.asarray(r) - d > 3.0) & ~mar
    lh, nh = ndi.label(hondo); tam = np.bincount(lh.ravel())
    hondo = np.isin(lh, np.flatnonzero(tam >= 5e6 / res ** 2)) & (lh > 0)        # solo depresiones de 5 km² o más
    r = g.resolve_flats(r)
    fd = g.flowdir(r, nodata_out=np.int64(0))
    acc = g.accumulation(fd, nodata_out=0.0)
    umbral = umbral_km2 * 1e6 / res ** 2
    red = g.extract_river_network(fd, acc > umbral)
    A = np.asarray(acc) * res * res / 1e6
    geoms, areas = [], []
    a_ll = Transformer.from_crs(EPSG, 4326, always_xy=True)
    for ft in red["features"]:
        c = np.asarray(ft["geometry"]["coordinates"], float)
        if len(c) < 2: continue
        col = np.clip(((c[:, 0] - X0) / res).astype(int), 0, W - 1); fil = np.clip(((Y1 - c[:, 1]) / res).astype(int), 0, H - 1)
        tierra = ~(mar | hondo)[fil, col]
        # solo los tramos sobre tierra (en el mar, el relleno de depresiones también traza «ríos»), cada uno con el área de su punto más bajo
        cortes = np.flatnonzero(np.diff(np.r_[0, tierra.astype(np.int8), 0]))
        for i0, i1 in zip(cortes[::2], cortes[1::2]):
            i1 = min(len(c), i1 + 1)                                   # que el río llegue hasta la costa
            if i1 - i0 < 2: continue
            ln = shapely.simplify(shapely.LineString(c[i0:i1]), res * 0.4)
            q = np.asarray(ln.coords)
            lon, lat = a_ll.transform(q[:, 0], q[:, 1])
            geoms.append(shapely.to_wkb(shapely.LineString(np.round(np.column_stack([lon, lat]), 6))))
            areas.append(float(A[fil[i0:i1], col[i0:i1]][tierra[i0:i1]].max()))
    os.makedirs(os.path.dirname(salida), exist_ok=True)
    if os.path.exists(salida): os.remove(salida)
    write(salida, geometry=np.array(geoms, dtype=object), field_data=[np.round(np.array(areas), 2)], fields=["UPLAND_SKM"],
          geometry_type="LineString", crs="EPSG:4326", driver="GPKG", layer="rios")
    print(f"red derivada del relieve: {len(geoms)} tramos -> {salida}", flush=True)
    return salida


if __name__ == "__main__":
    red_desde_dem()
