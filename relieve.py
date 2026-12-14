"""Datos del relieve (compartido con masterrelieve3d; aquí lo usan los mapas hidrológicos): límite de la provincia (IGN), rejilla UTM, modelo de elevación (Copernicus GLO-30, GEM-15
o Terrarium), paletas hipsométricas, intervalos de las curvas y exportación (GeoTIFF del DEM recortado + curvas en GeoPackage).

    import relieve as rl
    geom = rl.limite("La Vega"); R = rl.rejilla(geom, 30)
    z = rl.dem(R, "cop30")                       # alturas en metros sobre la rejilla R

Todo se trabaja en EPSG:32619 (UTM 19N cubre toda la República Dominicana).
"""
import glob, hashlib, io, math, os, re, time, unicodedata
from concurrent.futures import ThreadPoolExecutor
import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
LIMITES = os.path.join(AQUI, "provincias.gpkg")
CAMPO = "TOPONIMIA"
EPSG = 32619
AUTOR = "@elisaurysuárez"              # autor de los créditos si no se pasa otro (relieve.AUTOR = "...")
FUENTE_LIMITE = "IGN"
INSPIRACION = "Inspirado en Milos Popovic"
NOMBRES_DEM = {"cop30": "Copernicus GLO-30", "gem15": "GEM-15 © Google (CC BY 4.0)", "terrarium": "AWS Terrarium (SRTM)"}
RES_DEM = {"cop30": 30, "gem15": 15, "terrarium": 20}
UA = {"User-Agent": "hidrologia_3d/1.0"}


# ---------------------------------------------------------------- paletas (tidyterra / cpt-city)
def _hex(h): return tuple(int(h[k:k + 2], 16) for k in (1, 3, 5))


def rampa(cols, n):
    """colorRampPalette(cols)(n) de R: interpolación lineal en RGB, n colores (float 0..255)."""
    c = np.array([_hex(h) if isinstance(h, str) else h for h in cols], np.float64); t = np.linspace(0, 1, len(cols)); u = np.linspace(0, 1, n)
    return np.round(np.stack([np.interp(u, t, c[:, k]) for k in range(3)], -1))


# «dem_poster» de tidyterra (cpt-city, Thomas Dewez): los colores de la tabla en orden de altura
DEM_POSTER = ["#006147", "#107A2F", "#E8D77D", "#A14300", "#9E0000", "#6E6E6E", "#FFFFFF", "#FFFFFF"]
# Como en el código de Milos: hypso.colors2(n = 12, palette = "dem_poster") y un tramo de 6 colores. Su leyenda corresponde a
# pal_vec[3:8] (verde -> amarillo -> ocre -> marrón -> rojo -> granate; comprobado midiendo la barra de color de tuscany-tanaka-2d.png),
# repartidos por igual entre la altura mínima y la máxima de la zona.
PALETAS = {
    "dem_poster": rampa(DEM_POSTER, 12)[2:8],
    "dem_poster_completa": rampa(DEM_POSTER[:7], 7),
    "dem_screen": rampa(["#008435", "#33CC00", "#F4F071", "#F4BD45", "#99642B", "#FFFFFF"], 6),
    "dem_print": rampa(["#336600", "#81C31F", "#FFFFCC", "#F4BD45", "#66330C", "#663300", "#FFFFFF"], 7),
    "wiki_2_0": rampa(["#ACD0A5", "#94BF8B", "#A8C68F", "#BDCC96", "#D1D7AB", "#E1E4B5", "#EFEBC0", "#E8E1B6", "#DED6A3", "#D3CA9D",
                       "#CAB982", "#C3A76B", "#B9985A", "#AA8753", "#AC9A7C", "#BAAE9A", "#CAC3B8", "#E0DED8", "#F5F4F2"], 19),
}
NOMBRES_PALETA = {"dem_poster": "dem_poster (Milos)", "dem_poster_completa": "dem_poster completa (hasta el blanco de las cumbres)",
                  "dem_screen": "dem_screen", "dem_print": "dem_print", "wiki_2_0": "wiki-2.0 (tonos suaves)"}


def _a_lab(rgb):
    c = np.asarray(rgb, np.float64) / 255; c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    xyz = c @ np.array([[0.4124564, 0.2126729, 0.0193339], [0.3575761, 0.7151522, 0.1191920], [0.1804375, 0.0721750, 0.9503041]])
    xyz = xyz / np.array([0.95047, 1.0, 1.08883]); f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def _de_lab(lab):
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]; fy = (L + 16) / 116; fx = fy + a / 500; fz = fy - b / 200
    inv = lambda f: np.where(f ** 3 > 216 / 24389, f ** 3, (116 * f - 16) / (24389 / 27))
    xyz = np.stack([inv(fx), inv(fy), inv(fz)], -1) * np.array([0.95047, 1.0, 1.08883])
    c = xyz @ np.array([[3.2404542, -0.9692660, 0.0556434], [-1.5371385, 1.8760108, -0.2040259], [-0.4985314, 0.0415560, 1.0572252]])
    c = np.where(c > 0.0031308, 1.055 * np.clip(c, 0, None) ** (1 / 2.4) - 0.055, 12.92 * c)
    return np.clip(c * 255, 0, 255)


def aclarar(rgb, cuanto):
    """colorspace::lighten(col, amount) (relativo, en HCL): la luminosidad se acerca al blanco en `cuanto` (0..1)."""
    lab = _a_lab(np.asarray(rgb, np.float64)); lab[..., 0] = lab[..., 0] + (100 - lab[..., 0]) * cuanto; return _de_lab(lab)


def oscurecer(rgb, cuanto):
    """colorspace::darken(col, amount): la luminosidad baja en `cuanto` (0..1) de su valor."""
    lab = _a_lab(np.asarray(rgb, np.float64)); lab[..., 0] = lab[..., 0] * (1 - cuanto); return _de_lab(lab)


def lut(paleta="dem_poster", n=1024):
    """Tabla de n colores (float 0..255) de la paleta, interpolada en CIELAB como scale_fill_gradientn de ggplot."""
    cols = PALETAS.get(paleta, PALETAS["dem_poster"])
    lab = _a_lab(cols); t = np.linspace(0, 1, len(cols)); u = np.linspace(0, 1, n)
    return _de_lab(np.stack([np.interp(u, t, lab[:, k]) for k in range(3)], -1)).astype(np.float32)


def colores_curvas(paleta="dem_poster", modo="milos"):
    """(claro, oscuro) de las curvas iluminadas. modo "milos": lighten(pal[2], 0.15) y darken(pal[5], 0.25) como en su código
    (con dem_poster: amarillo pálido del lado de la luz y granate oscuro del lado en sombra);
    "bn": blanco y negro (Tanaka clásico)."""
    if modo == "bn": return np.array([255.0, 255, 255]), np.array([10.0, 10, 10])
    cols = PALETAS.get(paleta, PALETAS["dem_poster"])
    return aclarar(cols[1], 0.15), oscurecer(cols[min(4, len(cols) - 1)], 0.25)


# ---------------------------------------------------------------- textos y nombres
def nombre_dem(dem):
    return NOMBRES_DEM.get(str(dem or "cop30").strip(), "DEM propio")


def _norm(t):
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", str(t).lower()).encode("ascii", "ignore").decode()).strip()


def slug(s):
    return _norm(s).replace(" ", "_")


def bonito(n):
    """«SAN JOSÉ DE OCOA» -> «San José de Ocoa»."""
    return str(n).title().replace(" De ", " de ").replace(" Del ", " del ")


# ---------------------------------------------------------------- límites y rejilla
def provincias():
    """Lista [(etiqueta, valor)] de las 32 provincias del IGN, en orden alfabético."""
    from pyogrio import raw
    _, _, _, campos = raw.read(LIMITES, read_geometry=False, columns=[CAMPO])
    nombres = sorted(set(str(v) for v in campos[0]), key=_norm)
    return [(bonito(n), n) for n in nombres]


def nombre_oficial(provincia):
    """Nombre de la provincia tal como lo escribe el IGN («San Jose de Ocoa» -> «SAN JOSÉ DE OCOA»); si no aparece, el dado."""
    return next((v for _, v in provincias() if _norm(v) == _norm(provincia)), provincia)


def limite(provincia):
    """Geometría shapely (EPSG:32619) de la provincia en provincias.gpkg (IGN). Acepta mayúsculas/minúsculas y sin tildes."""
    import shapely
    from shapely.ops import unary_union
    from pyogrio import raw
    meta, _, geom, campos = raw.read(LIMITES, force_2d=True)
    col = campos[list(meta["fields"]).index(CAMPO)]
    sel = [shapely.from_wkb(g) for g, v in zip(geom, col) if g is not None and _norm(v) == _norm(provincia)]
    if not sel: raise SystemExit(f"«{provincia}» no está en {os.path.basename(LIMITES)}. Valores: {sorted(set(map(str, col)))}")
    return unary_union([shapely.make_valid(g) for g in sel])


def rejilla(geom, res=30, borde=600):
    """Rejilla UTM alineada a `res` que cubre la provincia con un borde: dict(X0, Y1, W, H, RES)."""
    x0, y0, x1, y1 = geom.bounds
    X0 = math.floor((x0 - borde) / res) * res; Y0 = math.floor((y0 - borde) / res) * res
    X1 = math.ceil((x1 + borde) / res) * res; Y1 = math.ceil((y1 + borde) / res) * res
    return dict(X0=float(X0), Y1=float(Y1), W=int((X1 - X0) // res), H=int((Y1 - Y0) // res), RES=float(res))


def transform(R):
    from rasterio.transform import from_origin
    return from_origin(R["X0"], R["Y1"], R["RES"], R["RES"])


def mascara(geom, R, sobre=2):
    """Fracción (0..1) de cada píxel dentro de la provincia, con bordes suavizados (rasteriza a 1/sobre del píxel y promedia)."""
    from rasterio.features import rasterize
    from rasterio.transform import from_origin
    H, W = R["H"] * sobre, R["W"] * sobre; r = R["RES"] / sobre
    m = rasterize([(geom, 1)], out_shape=(H, W), transform=from_origin(R["X0"], R["Y1"], r, r), fill=0, dtype="uint8")
    return m.reshape(R["H"], sobre, R["W"], sobre).mean((1, 3)).astype(np.float32)


def bbox_ll(R, margen=0.0):
    from pyproj import Transformer
    t = Transformer.from_crs(EPSG, 4326, always_xy=True)
    X1 = R["X0"] + R["W"] * R["RES"]; Y0 = R["Y1"] - R["H"] * R["RES"]
    ll = [t.transform(x, y) for x in (R["X0"], X1) for y in (Y0, R["Y1"])]
    return (min(p[0] for p in ll) - margen, min(p[1] for p in ll) - margen, max(p[0] for p in ll) + margen, max(p[1] for p in ll) + margen)


# ---------------------------------------------------------------- modelo de elevación
def _terrarium(bb, z=13):
    """Mosaico de teselas AWS Terrarium (SRTM) que cubre bb=(lon0, lat0, lon1, lat1). Devuelve (alturas, transform en Web Mercator)."""
    import httpx
    from PIL import Image
    from rasterio.transform import from_origin
    n = 2 ** z; tx = lambda lo: (lo + 180) / 360 * n; ty = lambda la: (1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * n
    x0, x1 = int(tx(bb[0])) - 1, int(tx(bb[2])) + 1; y0, y1 = int(ty(bb[3])) - 1, int(ty(bb[1])) + 1
    mos = np.zeros(((y1 - y0 + 1) * 256, (x1 - x0 + 1) * 256), np.float32)

    def pedir(xy):
        x, y = xy; url = f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"; err = None
        for k in range(5):
            try:
                r = httpx.get(url, timeout=60, follow_redirects=True); r.raise_for_status()
                a = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"), np.float32); return x, y, a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
            except Exception as e:
                err = e; time.sleep(1 + k)
        raise err
    with ThreadPoolExecutor(8) as ex:
        for x, y, a in ex.map(pedir, [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]):
            mos[(y - y0) * 256:(y - y0 + 1) * 256, (x - x0) * 256:(x - x0 + 1) * 256] = a
    c = 2 * math.pi * 6378137.0; res = c / (256 * n)
    return mos, from_origin(x0 * 256 * res - c / 2, c / 2 - y0 * 256 * res, res, res)


def dem(R, fuente="terrarium", trabajo="trabajo_hidro", nombre="prov", progreso=None):
    """Alturas (m) en la rejilla R. fuente: "cop30" (Copernicus GLO-30, defecto), "gem15" (Google, 15 m), "terrarium" (AWS/SRTM)
    o GeoTIFF propios (cualquier CRS) separados por ";". Se guarda en caché en `trabajo`."""
    import httpx, rasterio
    from rasterio.warp import reproject, Resampling
    P = progreso or (lambda f, t="": None)
    fuente = str(fuente or "cop30").strip()
    clave = fuente if fuente in NOMBRES_DEM else "propio_" + hashlib.md5(fuente.encode()).hexdigest()[:8]
    os.makedirs(trabajo, exist_ok=True)
    df = os.path.join(trabajo, f"{nombre}_dem_{clave}_{int(R['RES'])}m_{R['W']}x{R['H']}.npy")
    if os.path.exists(df): return np.load(df)
    bb = bbox_ll(R); tf = transform(R); H, W = R["H"], R["W"]; z = np.full((H, W), np.nan, np.float32)

    def poner(src_band, **kw):
        tmp = np.full((H, W), np.nan, np.float32)
        reproject(src_band, tmp, dst_transform=tf, dst_crs=f"EPSG:{EPSG}", resampling=Resampling.bilinear, dst_nodata=np.nan, **kw)
        m = np.isnan(z) & ~np.isnan(tmp); z[m] = tmp[m]
    if fuente == "gem15":
        import gem15
        for u in gem15.fuentes(bb):
            with gem15.abrir(u, trabajo) as s_: poner(rasterio.band(s_, 1), src_nodata=(np.nan if s_.nodata is None else s_.nodata))
    elif fuente == "terrarium":
        mos, tf_m = _terrarium(bb); poner(mos, src_transform=tf_m, src_crs="EPSG:3857")
    else:
        archivos = []
        if fuente == "cop30":
            hojas = [(la, lo) for la in range(math.floor(bb[1]), math.floor(bb[3]) + 1) for lo in range(math.floor(bb[0]), math.floor(bb[2]) + 1)]
            for k, (la, lo) in enumerate(hojas):
                n = f"Copernicus_DSM_COG_10_{'N' if la >= 0 else 'S'}{abs(la):02d}_00_{'E' if lo >= 0 else 'W'}{abs(lo):03d}_00_DEM"
                f = os.path.join(trabajo, n + ".tif")
                if not os.path.exists(f):
                    P(0.10 + 0.25 * k / len(hojas), f"Descargando Copernicus GLO-30: hoja {k + 1} de {len(hojas)}…")
                    r = None
                    for intento in range(4):
                        try:
                            r = httpx.get(f"https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif", timeout=300, follow_redirects=True, headers=UA)
                            if r.status_code in (200, 404): break
                        except Exception:
                            pass
                        time.sleep(2 + 2 * intento)
                    if r is None or r.status_code != 200:
                        print(f"  AVISO: no se pudo bajar {n} (código {getattr(r, 'status_code', 'sin respuesta')}); esa zona saldrá sin relieve"); continue
                    open(f, "wb").write(r.content)
                archivos.append(f)
        else:
            for pat in fuente.split(";"): archivos += glob.glob(pat.strip())
        if not archivos: raise SystemExit("No hay DEM para esta zona")
        for f in archivos:
            with rasterio.open(f) as s_: poner(rasterio.band(s_, 1))
    z = np.nan_to_num(z, nan=0.0); np.save(df, z); return z


# ---------------------------------------------------------------- curvas: intervalo y cortes
INTERVALOS = (10, 20, 25, 50, 100, 200, 250, 500)


def intervalo_auto(zmin, zmax, bandas=10):
    """Equidistancia «bonita» para unas `bandas` franjas, como los 200 m de Milos en Toscana (≈ 2000 m de desnivel)."""
    d = max(1.0, zmax - zmin)
    return min(INTERVALOS, key=lambda i: abs(d / i - bandas))


def cortes(zmin, zmax, intervalo):
    """Como en el código de Milos: de floor(min/50)*50 en pasos de `intervalo` hasta cubrir el máximo."""
    b0 = math.floor(zmin / 50) * 50
    n = max(1, math.ceil((zmax - b0) / intervalo))
    return b0 + intervalo * np.arange(n + 1, dtype=np.float64)


# ---------------------------------------------------------------- exportación
def exportar_dem(z, dentro, R, archivo):
    """GeoTIFF del DEM recortado a la provincia (float32, NaN fuera)."""
    import rasterio
    with rasterio.open(archivo, "w", driver="GTiff", width=R["W"], height=R["H"], count=1, dtype="float32", crs=f"EPSG:{EPSG}",
                       transform=transform(R), nodata=np.nan, compress="deflate", predictor=3, tiled=True) as d:
        d.write(np.where(dentro, z, np.nan).astype(np.float32), 1)
        d.update_tags(DESCRIPCION="Elevación (m) recortada a la provincia")
    return archivo


def exportar_curvas(zs, R, geom, niveles, archivo):
    """Curvas de nivel (las mismas del mapa) en GeoPackage, recortadas a la provincia: una MultiLineString por nivel con su altura."""
    import contourpy, shapely
    from pyogrio.raw import write
    gen = contourpy.contour_generator(z=zs.astype(np.float64), name="serial", line_type="Separate")
    geoms, alt = [], []
    for lv in niveles:
        lineas = [l for l in gen.lines(float(lv)) if len(l) >= 2]
        if not lineas: continue
        # índice de columna/fila -> coordenadas UTM del centro del píxel
        ml = shapely.MultiLineString([np.column_stack([R["X0"] + (l[:, 0] + 0.5) * R["RES"], R["Y1"] - (l[:, 1] + 0.5) * R["RES"]]) for l in lineas])
        partes = [p for p in shapely.get_parts(shapely.intersection(ml, geom)) if p.geom_type in ("LineString", "MultiLineString")]
        partes = [q for p in partes for q in shapely.get_parts(p) if q.length > 0]          # solo líneas (el recorte puede dejar puntos sueltos)
        if not partes: continue
        ml = shapely.MultiLineString(partes)
        geoms.append(shapely.to_wkb(ml)); alt.append(int(round(lv)))
    if not geoms: return None
    if os.path.exists(archivo): os.remove(archivo)
    write(archivo, geometry=np.array(geoms, dtype=object), field_data=[np.array(alt, np.int32)], fields=["elevacion_m"],
          geometry_type="MultiLineString", crs=f"EPSG:{EPSG}", driver="GPKG", layer="curvas_nivel", promote_to_multi=True)
    return archivo
