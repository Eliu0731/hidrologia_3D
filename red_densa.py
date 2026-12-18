"""Red densa de ríos propia (por ejemplo la que sale de QGIS, SAGA o GRASS sobre un DEM) con el orden de Strahler y el perfil
longitudinal del río principal de cada provincia.

    import red_densa as rd
    ruta = rd.obtener("https://drive.google.com/file/d/…/view")      # enlace de Drive (se baja una vez) o ruta de un archivo
    red = rd.preparar_red(ruta)                                       # orden de Strahler de toda la red, en caché
    rios = rd.rios(geom, red)                                         # [(línea Nx2 EPSG:32619, orden, longitud km)]
    linea, nombre = rd.rio_principal(geom, red)                       # curso del río principal dentro de la provincia
    d_km, z_m = rd.perfil(linea, D)                                   # perfil longitudinal sobre el DEM del mapa

El orden de Strahler se calcula sobre la red COMPLETA (no sobre el recorte de la provincia), para que un río que llega de otra provincia
traiga su orden real. El sentido del agua se toma del sentido en que están dibujadas las líneas si es coherente (las redes de QGIS,
SAGA y GRASS van de la naciente a la desembocadura); si no lo es, se orienta con el relieve: en cada red conectada el agua sale por el
extremo más bajo. El resultado queda en `trabajo_hidro/` como GeoPackage (EPSG:32619) con los campos `strahler` y `km_arriba`, con
cada línea dibujada en el sentido del agua.
"""
import os, re, sys, math, subprocess
import numpy as np

EPSG = 32619
CAMPOS_NOMBRE = ("nombre", "name", "NOMBRE", "NAME", "Nombre", "Name", "rio", "RIO", "Rio", "toponimia", "TOPONIMIA")


def id_drive(texto):
    """Identificador de un archivo de Google Drive a partir de su enlace (o None)."""
    m = re.search(r"/d/([\w-]{20,})", texto) or re.search(r"[?&]id=([\w-]{20,})", texto)
    if m: return m.group(1)
    return texto if re.fullmatch(r"[\w-]{25,}", texto) else None


def _ruta_vector(archivo):
    """Ruta legible por GDAL: GeoPackage, GeoJSON o shapefile, también dentro de un zip."""
    with open(archivo, "rb") as f: cab = f.read(16)
    if cab.startswith(b"PK"):
        import zipfile
        nombres = zipfile.ZipFile(archivo).namelist()
        dentro = next((n for n in nombres if n.lower().endswith((".gpkg", ".shp", ".geojson", ".json"))), None)
        if not dentro: raise SystemExit("El zip no tiene ningún .gpkg, .shp ni .geojson")
        return f"/vsizip/{os.path.abspath(archivo)}/{dentro}"
    return archivo


# Red densa de ríos de RD que se usa por defecto (Google Drive, compartida con «cualquiera con el enlace»)
FIJA = "https://drive.google.com/file/d/10Jtpw-UytFPErBC_T52Z01viBw1UNupJ/view"

def obtener(fuente, trabajo="trabajo_hidro", progreso=None, que="la red densa", prefijo="red_densa"):
    """Ruta local de un archivo vectorial (la red densa o las cuencas). fuente: ruta de un archivo (por ejemplo en /content/drive/MyDrive/…
    con Drive montado) o enlace de Google Drive compartido como «cualquier persona con el enlace» (se baja una vez con gdown y queda en `trabajo`)."""
    P = progreso or (lambda f, t="": None)
    fuente = str(fuente or "").strip()
    if not fuente and prefijo == "red_densa": fuente = FIJA          # sin enlace: la red densa fija
    if not fuente: raise SystemExit(f"Falta {que}: pega en el panel el enlace de Drive del archivo o su ruta.")
    if os.path.exists(fuente): return _ruta_vector(fuente)
    fid = id_drive(fuente)
    if not fid: raise SystemExit(f"No encuentro {que} «{fuente}»: tiene que ser un enlace de Google Drive o la ruta de un archivo.")
    os.makedirs(trabajo, exist_ok=True)
    hechos = [f for f in os.listdir(trabajo) if f.startswith(f"{prefijo}_{fid}.") and not f.endswith(".part")]
    if hechos: return _ruta_vector(os.path.join(trabajo, hechos[0]))
    P(None, f"Bajando {que} de Google Drive (una sola vez por sesión)…")
    try: import gdown
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "-q", "install", "gdown"], check=True); import gdown
    tmp = os.path.join(trabajo, f"{prefijo}_{fid}.part")
    r = gdown.download(id=fid, output=tmp, quiet=False)
    if not r or not os.path.exists(tmp) or os.path.getsize(tmp) < 1000:
        raise SystemExit(f"No se pudo bajar {que} de Drive. Revisa que el archivo esté compartido como «Cualquier persona con el enlace», "
                         "o monta tu Drive y pega la ruta del archivo (/content/drive/MyDrive/…).")
    with open(tmp, "rb") as f: cab = f.read(64)
    if cab.lstrip().lower().startswith((b"<!doctype html", b"<html")):
        os.remove(tmp); raise SystemExit("Drive devolvió una página en vez del archivo: compártelo como «Cualquier persona con el enlace».")
    ext = ".gpkg" if cab.startswith(b"SQLite format 3") else ".zip" if cab.startswith(b"PK") else ".geojson" if cab.lstrip()[:1] == b"{" else ".dat"
    destino = os.path.join(trabajo, f"{prefijo}_{fid}{ext}"); os.replace(tmp, destino)
    return _ruta_vector(destino)


def _capa_lineas(ruta):
    import pyogrio
    capas = pyogrio.list_layers(ruta)
    lin = [str(n) for n, t in capas if t and "line" in str(t).lower()]
    if not lin: raise SystemExit("La red densa no tiene ninguna capa de líneas")
    if len(lin) > 1:
        lin.sort(key=lambda n: -pyogrio.read_info(ruta, layer=n)["features"])
    return lin[0]


def _union(n, pares):
    """Componentes (etiquetas 0..k-1) de n elementos unidos por los pares (i, j)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    if len(pares) == 0: return np.arange(n)
    pares = np.asarray(pares)
    m = coo_matrix((np.ones(len(pares), np.int8), (pares[:, 0], pares[:, 1])), shape=(n, n))
    return connected_components(m, directed=False)[1]


def _nodos(ini, fin, tol):
    """Une los extremos que están a menos de `tol` m. Devuelve (nodo de inicio, nodo de fin, coordenadas de los nodos)."""
    from scipy.spatial import cKDTree
    pts = np.vstack([ini, fin])
    _, inv = np.unique(np.round(pts, 3), axis=0, return_inverse=True)      # duplicados exactos primero
    inv = inv.ravel(); k = inv.max() + 1
    rep = np.zeros((k, 2)); rep[inv] = pts
    lab = _union(k, cKDTree(rep).query_pairs(tol, output_type="ndarray")) if tol > 0 else np.arange(k)
    _, lab = np.unique(lab, return_inverse=True)
    nodo = lab[inv]; nn = nodo.max() + 1
    xy = np.zeros((nn, 2)); xy[nodo] = pts
    n = len(ini)
    return nodo[:n], nodo[n:], xy


def _orientar(u, v, xy, trabajo):
    """Devuelve una máscara de los tramos que hay que invertir para que todos vayan aguas abajo, y cómo se decidió."""
    nn = len(xy); sal = np.bincount(u, minlength=nn); ent = np.bincount(v, minlength=nn)
    con = (sal + ent) > 0
    n_sal, n_ent = int((sal > 1).sum()), int((ent > 1).sum())            # nodos donde el agua se separaría / donde se juntan ríos
    if n_ent >= 3 and n_sal <= 0.05 * n_ent: return np.zeros(len(u), bool), "sentido de las líneas"
    if n_sal >= 3 and n_ent <= 0.05 * n_sal: return np.ones(len(u), bool), "sentido de las líneas (al revés)"
    # sentido incoherente: el agua sale por el extremo más bajo de cada red conectada y se recorre la red desde ahí
    import hidro
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import breadth_first_order
    dem, X0, Y1 = hidro.dem_isla(90, 11, trabajo)
    c = np.clip(((xy[:, 0] - X0) / 90).astype(int), 0, dem.shape[1] - 1); f = np.clip(((Y1 - xy[:, 1]) / 90).astype(int), 0, dem.shape[0] - 1)
    zn = np.nan_to_num(dem[f, c], nan=-1.0)
    comp = _union(nn, np.column_stack([u, v]))
    grado = sal + ent
    cand = np.flatnonzero(grado == 1)
    if not len(cand): cand = np.flatnonzero(con)
    orden = np.lexsort((zn[cand], comp[cand])); cand = cand[orden]
    _, primero = np.unique(comp[cand], return_index=True); salidas = cand[primero]
    raiz = nn                                                              # nodo virtual unido a todas las salidas
    a = np.r_[u, v, np.full(len(salidas), raiz)]; b = np.r_[v, u, salidas]
    g = coo_matrix((np.ones(len(a), np.int8), (a, b)), shape=(nn + 1, nn + 1)).tocsr()
    _, pred = breadth_first_order(g, raiz, directed=True, return_predecessors=True)
    inv = pred[v] == u                                                     # el padre de v es u: el agua va de v hacia u
    ambiguo = ~(inv | (pred[u] == v))
    inv[ambiguo] = zn[v[ambiguo]] > zn[u[ambiguo]]
    return inv, "relieve (extremo más bajo de cada red)"


def _strahler(u, v, largo):
    """Orden de Strahler y km aguas arriba (el recorrido más largo hasta la naciente) de cada tramo dirigido u -> v."""
    n = len(u); nn = int(max(u.max(), v.max())) + 1
    entra = [[] for _ in range(nn)]
    for e in range(n): entra[v[e]].append(e)
    sale = [[] for _ in range(nn)]
    for e in range(n): sale[u[e]].append(e)
    orden = np.zeros(n, np.int16); arriba = np.zeros(n); pend = np.array([len(x) for x in entra]); hecho = np.zeros(n, bool)
    cola = [e for e in range(n) if pend[u[e]] == 0]
    while cola:
        e = cola.pop(); a = u[e]
        ins = entra[a]
        if ins:
            o = [orden[i] for i in ins]; m = max(o); orden[e] = m + 1 if o.count(m) >= 2 else m
            arriba[e] = largo[e] + max(arriba[i] for i in ins)
        else: orden[e] = 1; arriba[e] = largo[e]
        hecho[e] = True
        b = v[e]; pend[b] -= 1
        if pend[b] == 0: cola.extend(sale[b])
    if not hecho.all():                                                    # ciclos (brazos que se separan y se vuelven a juntar)
        for e in np.flatnonzero(~hecho):
            ins = [i for i in entra[u[e]] if hecho[i]]
            orden[e] = max([orden[i] for i in ins], default=1); arriba[e] = largo[e] + max([arriba[i] for i in ins], default=0.0)
        print(f"  aviso: {int((~hecho).sum())} tramos en ciclos; su orden se tomó del tramo de arriba")
    return orden, arriba / 1000.0


def _cerrar_huecos(partes, nombres, hueco=75.0, tol=1.0, angulo=75.0):
    """Completa los tramos rotos: cada extremo suelto (que no toca ningún otro tramo) que queda a menos de `hueco` m de otro río y que
    «apunta» hacia él (su último trozo y el salto forman menos de `angulo` grados) se une con un tramo recto al punto más cercano de ese
    río, que se parte ahí. Las nacientes no se tocan: apuntan cuesta arriba, lejos de los demás ríos. Devuelve (partes, nombres, cuántos)."""
    import shapely
    from shapely.ops import substring
    if hueco is None or hueco <= 0 or not len(partes): return partes, nombres, 0
    C = lambda g: shapely.get_coordinates(g)
    ini, fin = C(shapely.get_point(partes, 0)), C(shapely.get_point(partes, -1))
    u, v, _ = _nodos(ini, fin, tol)
    nn = int(max(u.max(), v.max())) + 1; grado = np.bincount(u, minlength=nn) + np.bincount(v, minlength=nn)
    e0, e1 = np.flatnonzero(grado[u] == 1), np.flatnonzero(grado[v] == 1)
    e = np.r_[e0, e1]; fin_lado = np.r_[np.zeros(len(e0), bool), np.ones(len(e1), bool)]
    if not len(e): return partes, nombres, 0
    p = np.where(fin_lado[:, None], fin[e], ini[e])
    antes = np.where(fin_lado[:, None], C(shapely.get_point(partes[e], -2)), C(shapely.get_point(partes[e], 1)))
    t = p - antes; t /= np.maximum(np.hypot(t[:, 0], t[:, 1]), 1e-9)[:, None]
    pts = shapely.points(p)
    i, j = shapely.STRtree(partes).query(pts, predicate="dwithin", distance=hueco)
    ue, ve = u[e[i]], v[e[i]]
    ok = (j != e[i]) & (u[j] != ue) & (v[j] != ue) & (u[j] != ve) & (v[j] != ve)
    i, j = i[ok], j[ok]
    if not len(i): return partes, nombres, 0
    s = shapely.line_locate_point(partes[j], pts[i]); q = C(shapely.line_interpolate_point(partes[j], s))
    w = q - p[i]; d = np.hypot(w[:, 0], w[:, 1])
    ok = (d > tol) & ((w * t[i]).sum(1) >= np.cos(np.radians(angulo)) * d)
    i, j, s, q, d = i[ok], j[ok], s[ok], q[ok], d[ok]
    if not len(i): return partes, nombres, 0
    o = np.lexsort((d, i)); i, j, s, q, d = i[o], j[o], s[o], q[o], d[o]
    _, pri = np.unique(i, return_index=True); i, j, s, q = i[pri], j[pri], s[pri], q[pri]
    L = shapely.length(partes[j])
    s = np.where(s < tol, 0.0, np.where(L - s < tol, L, s))                       # cerca de una punta: se une a la punta, sin partir
    q = np.where((s == 0.0)[:, None], C(shapely.get_point(partes[j], 0)), np.where((s == L)[:, None], C(shapely.get_point(partes[j], -1)), q))
    nuevos, nom_nuevos, vistos = [], [], set()
    for k in range(len(i)):
        par = tuple(sorted([tuple(np.round(p[i[k]], 1)), tuple(np.round(q[k], 1))]))
        if par in vistos: continue                                                   # dos puntas sueltas que se buscan: un solo tramo
        vistos.add(par); nuevos.append(shapely.LineString([p[i[k]], q[k]])); nom_nuevos.append(nombres[e[i[k]]])
    cortes = {}
    for jj, ss, LL in zip(j, s, L):
        if 0.0 < ss < LL: cortes.setdefault(int(jj), []).append(float(ss))
    quitar = np.zeros(len(partes), bool); trozos, nom_trozos = [], []
    for jj, cs in cortes.items():
        quitar[jj] = True; cs = [0.0] + sorted(set(cs)) + [float(shapely.length(partes[jj]))]
        for a, b in zip(cs[:-1], cs[1:]):
            if b - a > 1e-6: trozos.append(substring(partes[jj], a, b)); nom_trozos.append(nombres[jj])
    partes = np.concatenate([partes[~quitar], np.array(trozos + nuevos, dtype=object)])
    nombres = np.concatenate([nombres[~quitar], np.array(nom_trozos + nom_nuevos, dtype=object)])
    return partes, nombres, len(nuevos)


def preparar_red(ruta, trabajo="trabajo_hidro", tol=1.0, progreso=None, hueco=75.0):
    """Calcula una vez el orden de Strahler de toda la red y la guarda (antes completa los tramos rotos: huecos de hasta `hueco` m, ver
    _cerrar_huecos; hueco=0 no los toca) (EPSG:32619, una línea por tramo, en el sentido del agua) con los
    campos strahler, km_arriba y nombre (si la red trae nombres). Devuelve la ruta del GeoPackage en caché."""
    import shapely, pyogrio
    from pyogrio.raw import read, write
    from pyproj import CRS, Transformer
    P = progreso or (lambda f, t="": None)
    base = re.sub(r"\W+", "_", os.path.basename(ruta.rstrip("/")))[:60]
    real = ruta[len("/vsizip/"):].split(".zip/")[0] + ".zip" if ruta.startswith("/vsizip/") else ruta
    salida = os.path.join(trabajo, f"strahler_{base}_{os.path.getsize(real)}_h{int(hueco or 0)}.gpkg")
    if os.path.exists(salida): return salida
    P(None, "Calculando el orden de Strahler de toda la red densa (una sola vez por sesión)…")
    capa = _capa_lineas(ruta); info = pyogrio.read_info(ruta, layer=capa)
    campo_nombre = next((c for c in CAMPOS_NOMBRE if c in list(info["fields"])), None)
    print(f"red densa: capa «{capa}», {info['features']} líneas, {info['crs']}" + (f", nombres en «{campo_nombre}»" if campo_nombre else ""), flush=True)
    meta, _, g, cols = read(ruta, layer=capa, columns=[campo_nombre] if campo_nombre else [])
    geoms = shapely.from_wkb(g)
    crs = info["crs"] or "EPSG:4326"
    if CRS.from_user_input(crs).to_epsg() != EPSG:
        t = Transformer.from_crs(crs, EPSG, always_xy=True)
        geoms = shapely.transform(geoms, lambda c: np.column_stack(t.transform(c[:, 0], c[:, 1])))
    else: geoms = shapely.force_2d(geoms)
    nombres = np.asarray(cols[0], dtype=object) if campo_nombre else np.full(len(geoms), None, dtype=object)
    partes, idx = shapely.get_parts(geoms, return_index=True)
    ok = (shapely.get_type_id(partes) == 1) & (shapely.get_num_coordinates(partes) >= 2)
    partes, idx = partes[ok], idx[ok]; nombres = nombres[idx]
    if hueco:
        partes, nombres, nh = _cerrar_huecos(partes, nombres, hueco, tol)
        print(f"tramos rotos completados: {nh} huecos de hasta {hueco:.0f} m unidos al río más cercano", flush=True)
    ini = shapely.get_coordinates(shapely.get_point(partes, 0)); fin = shapely.get_coordinates(shapely.get_point(partes, -1))
    u, v, xy = _nodos(ini, fin, tol)
    largo = shapely.length(partes)
    inv, como = _orientar(u, v, xy, trabajo)
    partes = np.where(inv, shapely.reverse(partes), partes); u, v = np.where(inv, v, u), np.where(inv, u, v)
    orden, arriba = _strahler(u, v, largo)
    print(f"orden de Strahler: {len(partes)} tramos, órdenes 1 a {int(orden.max())}; sentido del agua según el {como}", flush=True)
    if os.path.exists(salida): os.remove(salida)
    campos, datos = ["strahler", "km_arriba"], [orden.astype(np.int32), np.round(arriba, 3)]
    if campo_nombre: campos.append("nombre"); datos.append(np.array(["" if x is None else str(x) for x in nombres], dtype=object))
    write(salida, geometry=shapely.to_wkb(partes), field_data=datos, fields=campos, geometry_type="LineString",
          crs=f"EPSG:{EPSG}", driver="GPKG", layer="rios", spatial_index=True)
    return salida


def _leer_caja(red, geom, margen=0.0):
    import shapely
    from pyogrio.raw import read
    x0, y0, x1, y1 = geom.bounds
    meta, _, g, cols = read(red, bbox=(x0 - margen, y0 - margen, x1 + margen, y1 + margen))
    if g is None or not len(g): return np.array([], dtype=object), {}
    return shapely.from_wkb(g), {k: c for k, c in zip(meta["fields"], cols)}


def _puentes(linea, geom, borde, puente):
    """Partes de `linea` dentro de `geom` y, si la línea sale un momento y vuelve a entrar (salida de menos de `puente` m), esa salida
    pegada al borde, para que el río no se vea cortado (la red y el límite no siempre coinciden en la divisoria)."""
    import shapely
    dentro = shapely.intersection(linea, geom)
    trozos = [q for q in shapely.get_parts(dentro) if q.geom_type == "LineString"]
    if puente and trozos and not shapely.within(linea, geom):
        for q in shapely.get_parts(shapely.difference(linea, geom)):
            if q.geom_type != "LineString" or q.length > puente: continue
            c = np.asarray(q.coords)[:, :2]
            if shapely.distance(shapely.Point(c[0]), borde) > 1.0 or shapely.distance(shapely.Point(c[-1]), borde) > 1.0: continue
            pb = shapely.line_interpolate_point(borde, shapely.line_locate_point(borde, shapely.points(c)))
            trozos.append(shapely.LineString(shapely.get_coordinates(pb)))
    return trozos


def rios(geom, red, orden_min=1, recortar=True, puente=1500.0):
    """Ríos de la red densa dentro de la provincia: [(línea Nx2 EPSG:32619, orden de Strahler, longitud km)]; los tramos seguidos del
    mismo orden se unen en una sola línea. puente: si un río sale de la zona y vuelve a entrar en menos de esos metros, ese trozo se
    dibuja pegado al borde en vez de dejar el río cortado."""
    import shapely, hidro
    g, c = _leer_caja(red, geom, margen=puente or 0.0)
    if not len(g): return []
    sel = c["strahler"] >= (orden_min or 1)
    g = g[sel]; o = c["strahler"][sel].astype(int)
    if recortar:
        cerca = shapely.dwithin(g, geom, puente or 0.0); g, o = g[cerca], o[cerca]
    borde = shapely.boundary(geom)
    out = []
    for n in np.unique(o):                    # los tramitos de un mismo orden se unen en líneas largas (se dibujan y suavizan mejor)
        lin = [q for x in g[o == n] for q in shapely.get_parts(x) if q.geom_type == "LineString"]
        if not lin: continue
        unidas = shapely.get_parts(shapely.line_merge(shapely.multilinestrings(lin)))
        if recortar:
            unidas = [t for p in unidas if shapely.intersects(p, geom) for t in _puentes(p, geom, borde, puente)]
            if not unidas: continue
            unidas = shapely.get_parts(shapely.line_merge(shapely.multilinestrings(unidas)))
        for p in unidas:
            if p.geom_type == "LineString" and len(p.coords) >= 2: out.append((np.asarray(p.coords)[:, :2], int(n), p.length / 1000.0))
    return out


# nacientes conocidas (lat, lon): el río principal sigue al río de ese nombre desde aquí, aunque otro afluente sea más largo
# (el Camú es más largo que el curso alto del Yuna, pero el Yuna nace en el cerro Montoso, en Bonao).
NACIENTES_CONOCIDAS = {"Río Yuna": (18.78778, -70.41806)}


def naciente_conocida(nombre):
    """(x, y) en EPSG:32619 de la naciente conocida del río `nombre`, o None."""
    import unicodedata
    clave = lambda t: "".join(c for c in unicodedata.normalize("NFD", str(t or "")) if unicodedata.category(c) != "Mn").lower().replace("rio ", "").strip()
    for k, (la, lo) in NACIENTES_CONOCIDAS.items():
        if nombre and clave(k) == clave(nombre):
            from pyproj import Transformer
            return Transformer.from_crs(4326, 32619, always_xy=True).transform(lo, la)
    return None


def rios_principales(geom, red, n=1, min_km=5.0, fuente=None, radio=2000.0, salto=12000.0):
    """Los `n` ríos principales de la provincia. El primero es el recorrido más largo DENTRO de la provincia siguiendo el agua
    (así no se elige un río que solo hace de frontera); los siguientes, los recorridos más largos que quedan sin tocar los ya
    elegidos (los grandes afluentes), si miden al menos `min_km` y la quinta parte del primero.
    Devuelve [dict(linea=Nx2 en el sentido del agua, de su primer a su último punto dentro; nombre=None o el de la red;
    nace=True si empieza en su naciente dentro de la provincia, False si entra desde otra provincia)].
    fuente: (x, y) de la naciente conocida del río principal (ver NACIENTES_CONOCIDAS). Si cae dentro, el primero va desde el cauce
    mayor a menos de `radio` m de ese punto (subiendo por su brazo más largo) hasta donde el agua sale del mapa."""
    import shapely
    g, c = _leer_caja(red, geom)
    if not len(g): return []
    dentro = shapely.intersects(g, geom); g = g[dentro]
    k = c["km_arriba"][dentro].astype(float)
    nom = c.get("nombre"); nom = nom[dentro] if nom is not None else None
    ini = shapely.get_coordinates(shapely.get_point(g, 0)); fin = shapely.get_coordinates(shapely.get_point(g, -1))
    u, v, _ = _nodos(ini, fin, 1.0)
    zona = shapely.buffer(geom, 30.0); shapely.prepare(zona)
    largo_in = shapely.length(shapely.intersection(g, zona))
    con_entrada = set(int(b) for b in v)                                    # nodos a los que llega algún tramo
    usado = np.zeros(len(g), bool); orden_k = np.argsort(k, kind="stable"); out = []
    while len(out) < n:
        entra = {}
        for i in np.flatnonzero(~usado): entra.setdefault(int(v[i]), []).append(i)
        arriba = np.zeros(len(g)); mejor = np.full(len(g), -1)
        for e in orden_k:                                                   # de la naciente hacia abajo (km_arriba crece aguas abajo)
            if usado[e]: continue
            ins = [i for i in entra.get(int(u[e]), []) if i != e]
            if ins:
                j = max(ins, key=lambda i: arriba[i]); mejor[e] = j; arriba[e] = largo_in[e] + arriba[j]
            else: arriba[e] = largo_in[e]
        arriba[usado] = -1
        camino = None
        if not out and fuente is not None and shapely.contains_xy(zona, *fuente):
            pf = shapely.Point(*fuente); d = shapely.distance(g, pf)
            cerca = np.flatnonzero((d <= radio) & ~usado)
            if len(cerca):
                e0 = int(cerca[np.argmax(k[cerca])])                       # el cauce mayor junto a la naciente
                sube, visto = [e0], {e0}
                while mejor[sube[-1]] >= 0 and int(mejor[sube[-1]]) not in visto:
                    sube.append(int(mejor[sube[-1]])); visto.add(sube[-1])
                sale = {}
                for i in range(len(g)): sale.setdefault(int(u[i]), []).append(i)
                # la desembocadura: el final del recorrido más largo; «llega» = los tramos cuya agua acaba ahí
                boca = int(np.argmax(arriba)); llega, pila = {boca}, [boca]
                while pila:
                    for i in entra.get(int(u[pila.pop()]), []):
                        if i not in llega: llega.add(i); pila.append(i)
                fin_xy = shapely.get_coordinates(shapely.get_point(g, -1))
                baja, cur = [], e0
                while True:                                                 # aguas abajo hasta que sale del mapa
                    sig = [i for i in sale.get(int(v[cur]), []) if i not in visto and not usado[i]]
                    if sig:
                        cur = max(sig, key=lambda i: k[i]); baja.append(cur); visto.add(cur); continue
                    if cur in llega or not llega: break
                    # la red se corta (p. ej. en el embalse de Hatillo): se sigue por el tramo más cercano, a menos de
                    # `salto` m, cuya agua sí llega a la desembocadura
                    d2 = shapely.distance(g, shapely.Point(*fin_xy[cur]))
                    cand = [i for i in np.flatnonzero(d2 <= salto) if int(i) in llega and int(i) not in visto and not usado[i]]
                    if not cand: break
                    cur = int(min(cand, key=lambda i: d2[i])); baja.append(cur); visto.add(cur)
                    print(f"  el río se corta a {d2[cur] / 1000:.1f} km (embalse o hueco en la red): se sigue aguas abajo")
                camino = list(reversed(baja)) + sube; e = camino[0]
                arriba[e] = float(sum(largo_in[i] for i in camino))
            else: print(f"  (la naciente conocida no está a menos de {radio / 1000:.0f} km de la red: se usa el recorrido más largo)")
        if camino is None:
            e = int(np.argmax(arriba))
            if arriba[e] <= 0: break
            if out and arriba[e] / 1000 < max(min_km, 0.2 * out[0]["km"]): break
            camino, visto = [e], {e}
            while mejor[camino[-1]] >= 0 and int(mejor[camino[-1]]) not in visto:
                camino.append(int(mejor[camino[-1]])); visto.add(camino[-1])
        usado[camino] = True
        coords = np.vstack([np.asarray(shapely.get_coordinates(g[i])) for i in reversed(camino)])
        adentro = np.flatnonzero(shapely.contains_xy(zona, coords[:, 0], coords[:, 1]))
        if len(adentro) < 2: continue
        nombre = None
        if nom is not None:
            vals = [str(nom[i]).strip() for i in camino if nom[i] not in (None, "") and str(nom[i]).strip()]
            if vals: nombre = max(set(vals), key=vals.count)
        nace = adentro[0] == 0 and int(u[camino[-1]]) not in con_entrada
        out.append(dict(linea=coords[adentro[0]:adentro[-1] + 1], nombre=nombre, nace=bool(nace), km=float(arriba[e]) / 1000))
    return out


def rio_principal(geom, red):
    """(línea del río principal, nombre o None); ver rios_principales."""
    r = rios_principales(geom, red, 1)
    return (r[0]["linea"], r[0]["nombre"]) if r else (None, None)


def perfil(linea, D, paso=None):
    """Perfil longitudinal: distancia desde la naciente (km) y altura (m) sobre el DEM del mapa, cada `paso` m (por defecto la
    resolución del DEM). Devuelve (km, altura del DEM, altura corregida): la corregida no sube nunca aguas abajo (quita los
    saltos de puentes, árboles y celdas mezcladas con las laderas)."""
    from scipy import ndimage as ndi
    import shapely
    R = D["R"]; paso = paso or R["RES"]
    ln = shapely.LineString(linea); L = ln.length
    d = np.linspace(0, L, max(2, int(L / paso) + 1))
    pts = shapely.get_coordinates(shapely.line_interpolate_point(ln, d))
    col = (pts[:, 0] - R["X0"]) / R["RES"] - 0.5; fil = (R["Y1"] - pts[:, 1]) / R["RES"] - 0.5
    z = ndi.map_coordinates(np.nan_to_num(D["z"], nan=0.0), [fil, col], order=1, mode="nearest")
    z = ndi.median_filter(z, size=5, mode="nearest")
    return d / 1000.0, z, np.minimum.accumulate(z)
