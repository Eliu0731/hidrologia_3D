"""Mapas hidrológicos por provincia de RD, en 2D y en 3D con Blender, al estilo del «Hydrologic map» de Milos Popovic:
relieve sombreado con tintas hipsométricas (verde en las tierras bajas, ocre y marrón en la montaña, gris claro en las cumbres),
ríos de HydroRIVERS con el grosor según su caudal medio y lagos de HydroLAKES en azul oscuro, título arriba a la izquierda y
créditos abajo a la izquierda sobre fondo crema.

    import mapa_hidro as mh
    mh.generar("San José de Ocoa", tipo="2d")
    mh.generar("Santiago", tipo="3d", blender=mh.instalar_blender(), gpu=True, pueblos=6, picos=3)

Encima se pueden poner pueblos, picos y montañas (capas.py / capas_geo.py, GeoNames). Junto a cada mapa se escriben el GeoTIFF del
DEM recortado a la provincia y un GeoPackage con los ríos (caudal y cuenca de cada tramo) y los lagos que se dibujaron.
"""
import json, math, os, shutil, subprocess, sys, tarfile
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage as ndi
Image.MAX_IMAGE_PIXELS = None
AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import relieve as rl
import hidro
import capas as cc
import red_densa as rd
import nombre_rio as nr
import cuencas as cu

BLENDER_URL = "https://download.blender.org/release/Blender4.2/blender-4.2.3-linux-x64.tar.xz"
HDRI_URL = "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/2k/photo_studio_loft_hall_2k.hdr"    # el HDRI de 3d-river-maps de Milos (CC0)
FUENTES = {"Regular": "FiraSans-Regular.ttf", "Medium": "FiraSans-Medium.ttf", "Light": "FiraSans-Light.ttf",
           "Serif": "LiberationSerif-Regular.ttf", "SerifBold": "LiberationSerif-Bold.ttf"}
MAX_VERTICES = 3.5e6
FONDOS = {"crema": (250, 249, 243), "blanco": (255, 255, 255), "arena": (236, 226, 205), "gris claro": (231, 231, 228),
          "gris oscuro": (44, 46, 50), "azul noche": (20, 29, 44), "negro": (12, 12, 14)}
AGUA = (13, 44, 92)                    # azul marino de los ríos y lagos del mapa de Milos
PRINCIPAL = (22, 118, 206)             # azul más claro para resaltar el río principal y su perfil
SECUNDARIO = (64, 150, 222)            # los otros ríos principales (los que llevan su naciente marcada), un poco más claros y finos
ALTURA_PAIS = 3100.0                   # Pico Duarte ≈ 3098 m: tope de la escala de color común a todas las provincias

# Tintas hipsométricas sacadas del mapa de Alemania de Milos (de la tierra baja a las cumbres), sobre la altura normalizada 0..1
PALETAS = {
    "milos": [(0.00, (92, 128, 78)), (0.18, (112, 144, 88)), (0.32, (146, 158, 100)), (0.46, (184, 170, 122)), (0.60, (190, 150, 106)),
              (0.74, (164, 128, 100)), (0.87, (178, 170, 162)), (1.00, (240, 240, 238))],
    "verde": [(0.00, (70, 112, 66)), (0.30, (118, 150, 90)), (0.60, (168, 176, 120)), (0.85, (200, 192, 160)), (1.00, (242, 240, 232))],
    "arena": [(0.00, (196, 184, 150)), (0.35, (190, 160, 112)), (0.65, (164, 124, 88)), (0.85, (170, 158, 146)), (1.00, (240, 238, 234))],
    "gris": [(0.00, (200, 200, 196)), (0.50, (168, 166, 160)), (1.00, (238, 238, 236))],
    # como el «Hydrologic map» de Rumania de Milos: verde agua pálido en lo bajo, amarillo ocre en las colinas y marrón anaranjado en las cumbres
    "rumania": [(0.00, (208, 234, 208)), (0.10, (192, 224, 190)), (0.22, (196, 218, 168)), (0.36, (222, 214, 148)), (0.50, (230, 192, 112)),
                (0.66, (214, 156, 80)), (0.82, (180, 116, 58)), (1.00, (138, 86, 46))],
    # como «Rivers and terrain IBERIA»: verde amarillento cálido en lo bajo, beige y marrón tostado en las sierras, marrón oscuro en las cumbres
    "iberia": [(0.00, (178, 204, 132)), (0.12, (198, 214, 142)), (0.26, (220, 216, 152)), (0.40, (216, 192, 134)), (0.55, (192, 154, 102)),
               (0.70, (160, 116, 74)), (0.85, (122, 84, 54)), (1.00, (92, 62, 42))],
}
NOMBRES_PALETA = {"milos": "Milos (verde → ocre → marrón → gris)", "verde": "Verde (más vegetación)", "arena": "Arena (tonos secos)",
                  "gris": "Gris (que resalten los ríos)",
                  "rumania": "Rumania (verde agua → amarillo ocre → marrón anaranjado)",
                  "iberia": "Iberia (verde amarillento → marrón tostado)"}

# altura oficial de la naciente de algunos ríos (m): se rotula esta en vez de la del DEM cuando el río nace dentro del mapa.
# Todas las demás alturas del mapa (picos, perfil) salen del DEM.
NACIENTES_FIJAS = {"Río Ozama": 462.98}


def _clave(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(t or "")) if unicodedata.category(c) != "Mn").lower().replace("rio ", "").strip()


def fmt_alt(v, decimales=False):
    """«1 234 m»; con decimales (altura fija escrita a mano) se dejan como se escribieron: «462.98 m»."""
    if decimales and abs(v - round(v)) > 1e-9: return f"{v:,.2f}".rstrip("0").rstrip(".").replace(",", " ") + " m"
    return f"{v:,.0f} m".replace(",", " ")


def fuente(peso, px):
    try: return ImageFont.truetype(os.path.join(AQUI, "fuentes", FUENTES.get(peso, FUENTES["Regular"])), max(8, int(px)))
    except Exception:
        try: return ImageFont.truetype("DejaVuSerif.ttf" if peso.startswith("Serif") else "DejaVuSans.ttf", max(8, int(px)))
        except Exception: return ImageFont.load_default()


def tema(fondo=None, defecto="crema"):
    """Colores del lienzo según el fondo: fondo, tinta (texto principal) y suave (texto secundario)."""
    f = fondo if fondo not in (None, "", "auto") else defecto
    if isinstance(f, str):
        s = f.strip().lower()
        if s in FONDOS: rgb = FONDOS[s]
        elif s.startswith("#") and len(s) == 7: rgb = tuple(int(s[i:i + 2], 16) for i in (1, 3, 5))
        else:
            from matplotlib.colors import to_rgb
            rgb = tuple(int(round(255 * v)) for v in to_rgb(s))
    else: rgb = tuple(int(v) for v in f)[:3]
    if 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2] < 128:
        return dict(fondo=rgb, oscuro=True, tinta=(240, 238, 232), suave=(176, 172, 164))
    return dict(fondo=rgb, oscuro=False, tinta=(20, 20, 20), suave=(70, 70, 70))


def lut(paleta="milos", n=1024):
    pts = PALETAS.get(paleta, PALETAS["milos"]); t = np.array([p[0] for p in pts]); c = np.array([p[1] for p in pts], np.float64)
    lab = rl._a_lab(c); u = np.linspace(0, 1, n)
    return rl._de_lab(np.stack([np.interp(u, t, lab[:, k]) for k in range(3)], -1)).astype(np.float32)


# ---------------------------------------------------------------- Blender (igual que en masterrelieve3d)
def instalar_blender(destino="blender_portable"):
    """Descarga Blender 4.2 LTS portable (Linux) y devuelve la ruta al ejecutable. Útil en Google Colab."""
    exe = os.path.join(destino, "blender-4.2.3-linux-x64", "blender")
    if os.path.exists(exe): return exe
    os.makedirs(destino, exist_ok=True); tar = os.path.join(destino, "b.tar.xz")
    subprocess.run(["curl", "-sL", "-o", tar, BLENDER_URL], check=True)
    with tarfile.open(tar) as t: t.extractall(destino)
    os.remove(tar); return exe


def _comando_blender(params, blender):
    script = os.path.join(AQUI, "render_bl.py")
    blender = blender or os.environ.get("BLENDER") or shutil.which("blender")
    if blender: return [blender, "-b", "--python", script, "--", params]
    try:
        import bpy  # noqa: F401
        return [sys.executable, script, params]
    except ImportError:
        raise SystemExit("No encuentro Blender. En Colab:  blender = instalar_blender()  y  generar(..., blender=blender).\n"
                         "En tu PC:  pip install bpy  o instala Blender y pasa blender=r'C:\\...\\blender.exe'.")


def bajar_hdri(carpeta="trabajo_hidro", url=HDRI_URL):
    destino = os.path.join(carpeta, "hdri", os.path.basename(url))
    if os.path.exists(destino) and os.path.getsize(destino) > 10000: return os.path.abspath(destino)
    try:
        import httpx
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        r = httpx.get(url, timeout=300, follow_redirects=True); r.raise_for_status()
        open(destino, "wb").write(r.content); return os.path.abspath(destino)
    except Exception as e:
        print("  (no se pudo bajar el HDRI de Poly Haven:", repr(e)[:120], "; se usa la luz de sol)"); return None


def informar_dispositivo(salida_blender, pedida_gpu=False):
    lin = next((l for l in (salida_blender or "").splitlines() if l.startswith("DISPOSITIVO:")), None)
    disp = lin.split(":", 1)[1].strip() if lin else "desconocido (Blender no lo informó)"
    print(f"Render de Blender con: {disp}")
    if pedida_gpu and not disp.startswith("GPU"):
        print("AVISO: se pidió GPU pero Blender renderizó por CPU. Revisa que la sesión de Colab tenga GPU T4 y vuelve a ejecutar desde la celda 1.")
    return disp


# ---------------------------------------------------------------- datos
def _rellenar_saltos(linea, z, R, minimo=300.0):
    """Donde la red se corta (un embalse, un hueco) el río principal salta en línea recta; aquí ese salto se cambia por el camino
    más bajo sobre el DEM entre los dos extremos (por el vaso del embalse o el fondo del valle), para el mapa y el perfil."""
    linea = np.asarray(linea, float)
    if len(linea) < 2: return linea
    d = np.hypot(*np.diff(linea, axis=0).T); saltos = np.flatnonzero(d > minimo)
    if not len(saltos): return linea
    try: from skimage.graph import MCP_Geometric
    except Exception: return linea
    res, X0, Y1 = R["RES"], R["X0"], R["Y1"]; H, W = z.shape; partes, ini = [], 0
    for i in saltos:
        a, b = linea[i], linea[i + 1]; m = max(1500.0, 0.6 * d[i])
        c0 = int(max(0, (min(a[0], b[0]) - m - X0) / res)); c1 = int(min(W, (max(a[0], b[0]) + m - X0) / res) + 1)
        f0 = int(max(0, (Y1 - max(a[1], b[1]) - m) / res)); f1 = int(min(H, (Y1 - min(a[1], b[1]) + m) / res) + 1)
        pa = (int((Y1 - a[1]) / res) - f0, int((a[0] - X0) / res) - c0); pb = (int((Y1 - b[1]) / res) - f0, int((b[0] - X0) / res) - c0)
        sub = z[f0:f1, c0:c1]
        if sub.size == 0 or not all(0 <= p[0] < sub.shape[0] and 0 <= p[1] < sub.shape[1] for p in (pa, pb)): continue
        tope = np.nanmax([sub[pa], sub[pb]])
        coste = 1.0 + (np.clip(np.nan_to_num(sub, nan=1e4) - tope, 0, None) / 2.0) ** 2      # subir por encima del agua cuesta mucho
        try:
            mcp = MCP_Geometric(coste); mcp.find_costs([pa], [pb]); cam = np.asarray(mcp.traceback(pb), float)
        except Exception: continue
        xy = np.column_stack([X0 + (cam[:, 1] + c0 + 0.5) * res, Y1 - (cam[:, 0] + f0 + 0.5) * res])
        partes += [linea[ini:i + 1], xy[1:-1]]; ini = i + 1
    partes.append(linea[ini:])
    return np.vstack([p for p in partes if len(p)])


def preparar(provincia, dem="terrarium", res=None, rios="densa", lagos="hydrolakes", min_cuenca=None, trabajo="trabajo_hidro", progreso=None,
             red_densa=None, orden_min=1, principal=True, carpeta_datos="datos_capas", nombre_rio=None, nacientes=1, cuenca=None, cuencas=None, hueco=75.0, altura_naciente=None):
    """Límite IGN + rejilla + DEM + ríos + lagos de la provincia (+ el río principal y su perfil). Devuelve un dict con todo lo que usan los mapas.
    rios="densa": la red densa propia de `red_densa` (enlace de Drive o ruta), con el grosor según el orden de Strahler (desde `orden_min`).
    cuenca: número de la cuenca (ver cuencas.lista) del archivo `cuencas` (enlace de Drive o ruta): el mapa es de la cuenca completa
    y no de la provincia (`provincia` se ignora). hueco: con la red densa, une los tramos rotos con el río al que llegan si el hueco
    mide hasta esos metros (0: no se tocan)."""
    P = progreso or (lambda f, t="": None)
    Ph = lambda f, t="": P(0.25 if f is None else f, t)
    res = int(res or rl.RES_DEM.get(str(dem), 30))
    if cuenca is not None and str(cuenca) != "":
        P(0.03, "Leyendo la cuenca…")
        ruta_c = cu.obtener(cuencas, trabajo, lambda f, t="": P(0.03, t))
        geom = cu.limite(ruta_c, cuenca); provincia = cu.nombre(ruta_c, cuenca); nombre = cu.etiqueta(ruta_c, cuenca); ambito = "cuenca"
        if not (nombre_rio or "").strip(): nombre_rio = cu.rio(ruta_c, cuenca)       # la cuenca del río Dulce -> su río principal es el Dulce
        try: cubre = cu.texto_provincias(cu.provincias(geom))
        except Exception as e: cubre = ""; print("  (no se pudo ver qué provincias cubre:", repr(e)[:120], ")")
        area = geom.area / 1e6
        cubre = (f"Área de la cuenca: {area:,.1f} km²" if area < 100 else f"Área de la cuenca: {area:,.0f} km²").replace(",", " ").replace(".", ",") \
            + ("\n" + cubre if cubre else "")
        print(" ", cubre.replace("\n", " | "))
        print(f"{provincia}: {geom.area / 1e6:,.0f} km²".replace(",", " "))
    else:
        P(0.03, "Leyendo el límite de la provincia (IGN)…")
        provincia = rl.nombre_oficial(provincia); geom = rl.limite(provincia); nombre = rl.slug(provincia); ambito = "provincia"; cubre = ""
    R = rl.rejilla(geom, res)
    print(f"{rl.bonito(provincia) if ambito == 'provincia' else provincia}: {R['W'] * R['RES'] / 1000:.0f}×{R['H'] * R['RES'] / 1000:.0f} km, "
          f"rejilla {R['W']}×{R['H']} a {R['RES']:.0f} m")
    frac = rl.mascara(geom, R); dentro = frac > 0.5
    P(0.08, f"Descargando el relieve ({rl.nombre_dem(dem)}; la primera vez tarda, luego queda en caché)…")
    z = rl.dem(R, dem, trabajo, nombre, progreso=P)
    v = z[dentro] if dentro.any() else z.ravel(); lo, hi = float(np.nanmin(v)), float(np.nanmax(v))
    print(f"alturas de {lo:.0f} a {hi:.0f} m")
    lr, fr, red, modo = [], None, None, "caudal"
    if rios == "densa":
        P(0.20, "Leyendo la red densa de ríos…")
        red = rd.preparar_red(rd.obtener(red_densa, trabajo, Ph), trabajo, progreso=Ph, hueco=hueco)
        lr, fr, modo = rd.rios(geom, red, orden_min), "densa", "strahler"
        print(f"ríos: {len(lr)} tramos de la red densa" + (f", órdenes {min(t[1] for t in lr)} a {max(t[1] for t in lr)}" if lr else ""))
    elif rios:
        P(0.22, "Leyendo los ríos (HydroRIVERS; la primera vez se descarga)…" if rios != "dem" else "Leyendo la red de ríos derivada del relieve…")
        lr, fr = hidro.rios(geom, rios, trabajo, Ph)
        lr = [t for t in lr if t[2] >= (min_cuenca or 0)]
        print(f"ríos: {len(lr)} tramos ({hidro.CREDITOS[fr]})" + (f", caudal máximo {max(t[1] for t in lr):.1f} m³/s" if lr else ""))
        fuente_red = hidro.RIOS_DEM if fr == "dem" else hidro._buscar(hidro.RIOS_HS, trabajo)
        if principal and fuente_red and os.path.exists(fuente_red): red = rd.preparar_red(fuente_red, trabajo, progreso=Ph)
    rp, nrp, perf, rps = None, None, None, []
    if principal and red and lr:
        P(0.27, "Buscando el río principal y su perfil longitudinal…")
        fuente = rd.naciente_conocida(nombre_rio)                         # p. ej. el Yuna: no confundirlo con el Camú, más largo
        rps = rd.rios_principales(geom, red, max(1, int(nacientes or 0)), fuente=fuente)
        for r in rps: r["linea"] = _rellenar_saltos(r["linea"], z, R)        # el río no salta en recto sobre los embalses
        if rps:
            rp, nrp = rps[0]["linea"], rps[0]["nombre"]
            nrp = nr.bonito(nombre_rio.strip()) if (nombre_rio or "").strip() else nr.nombrar(rp, geom, carpeta_datos, nombre, nrp)
            rps[0]["nombre"] = nrp
            for r in rps[1:]: r["nombre"] = nr.nombrar(r["linea"], geom, carpeta_datos, nombre, r["nombre"], geonames=False, avisar=False)
    ll, fl = [], None
    if lagos:
        P(0.30, "Leyendo los lagos y embalses…")
        ll, fl = hidro.lagos(geom, lagos, trabajo, nombre, Ph)
        print(f"lagos: {len(ll)} ({hidro.CREDITOS[fl]}), {sum(p.area for p in ll) / 1e6:.1f} km²")
    D = dict(provincia=provincia, nombre=nombre, ambito=ambito, cubre=cubre, geom=geom, R=R, frac=frac, dentro=dentro, z=z, dem=dem, limites=(lo, hi),
             rios=lr, fuente_rios=fr, modo_rios=modo, lagos=ll, fuente_lagos=fl, principal=rp, nombre_principal=nrp, perfil=None,
             nace_principal=bool(rps and rps[0]["nace"]), nacientes=[],
             secundarios=[r["linea"] for r in rps[1:int(nacientes or 0)]])
    if nacientes:                                                       # dónde nace cada río principal y a qué altura (del DEM del mapa)
        for i, r in enumerate(rps[:int(nacientes)]):
            x, y = r["linea"][0]
            cx = int((x - R["X0"]) / R["RES"]); cy = int((R["Y1"] - y) / R["RES"])
            if not (0 <= cx < z.shape[1] and 0 <= cy < z.shape[0]): continue
            zz = z[max(0, cy - 1):cy + 2, max(0, cx - 1):cx + 2]; zz = zz[np.isfinite(zz)]
            if not zz.size: continue
            D["nacientes"].append(dict(x=float(x), y=float(y), altura=float(np.median(zz)), nombre=r["nombre"], nace=r["nace"],
                                       principal=(i == 0), km=round(r["km"], 1)))
            print(f"  {'nace' if r['nace'] else 'entra a la ' + ambito} a {D['nacientes'][-1]['altura']:.0f} m: "
                  f"{r['nombre'] or ('río principal' if i == 0 else 'afluente')} ({r['km']:.1f} km dentro)")
    if rp is not None and len(rp) >= 2:
        D["perfil"] = rd.perfil(rp, D)
        km, zz, zc = D["perfil"]
        if D["nacientes"] and D["nacientes"][0]["principal"]: D["nacientes"][0]["altura"] = float(zc[0])
        print(f"río principal{' (' + nrp + ')' if nrp else ''}: {km[-1]:.1f} km dentro de la {ambito}, de {zc[0]:.0f} a {zc[-1]:.0f} m")
    # altura fija de la naciente del río principal: la escrita en el panel o, si el río nace en el mapa, la de NACIENTES_FIJAS
    fija = altura_naciente
    if fija is None and nrp and D["nace_principal"]:
        fija = next((v for k, v in NACIENTES_FIJAS.items() if _clave(k) == _clave(nrp)), None)
    if fija is not None:
        D["altura_naciente"] = float(fija)
        if D["nacientes"] and D["nacientes"][0]["principal"]:
            D["nacientes"][0]["altura"] = float(fija); D["nacientes"][0]["fija"] = True
        print(f"  naciente del río principal fijada en {fmt_alt(float(fija), True)} (el DEM da {D['perfil'][2][0]:.0f} m)" if D.get("perfil") else
              f"  naciente del río principal fijada en {fmt_alt(float(fija), True)}")
    return D


def _redimensionar(a, w, h, metodo):
    return np.asarray(Image.fromarray(np.ascontiguousarray(a, dtype=np.float32), "F").resize((w, h), metodo), np.float32)


def _a_tamano(D, lado):
    """(z, frac, m/px) remuestreados para que el lado largo del mapa mida `lado` px."""
    R = D["R"]; f = lado / max(R["W"], R["H"]); w, h = max(2, round(R["W"] * f)), max(2, round(R["H"] * f))
    m = Image.BOX if f < 1 else Image.BICUBIC
    return _redimensionar(D["z"], w, h, m), np.clip(_redimensionar(D["frac"], w, h, Image.BOX if f < 1 else Image.BILINEAR), 0, 1), R["RES"] / f


# ---------------------------------------------------------------- relieve sombreado con tintas hipsométricas
def sombreado(z, cs, azimut=315, altura=45, exag=1.5):
    """Sombreado multidireccional (0..~1.4, 1 = llano): luz principal desde `azimut` y tres de relleno, como el relieve suave de rayshader."""
    gy, gx = np.gradient(z.astype(np.float32) * exag, cs)
    nx, ny, nz = -gx, gy, np.ones_like(gx); n = np.sqrt(nx * nx + ny * ny + 1); nx, ny, nz = nx / n, ny / n, nz / n
    tot = np.zeros_like(z, np.float32); peso = 0
    for da, w in ((0, 0.6), (-45, 0.15), (45, 0.15), (-90, 0.10)):
        a, e = math.radians(azimut + da), math.radians(altura)
        l = (math.cos(e) * math.sin(a), math.cos(e) * math.cos(a), math.sin(e))
        tot += w * np.clip(nx * l[0] + ny * l[1] + nz * l[2], 0, 1); peso += w
    return tot / peso / math.sin(math.radians(altura))


TEXTURAS = {"milos": "Tintas hipsométricas y sombra suave (como Milos)",
            "detalle": "Tintas hipsométricas con sombreado fino (más detalle)",
            "suizo": "Estilo suizo (tonos claros, sombras azuladas, laderas al sol doradas)",
            "sombreado": "Sombreado gris clásico",
            "pendiente": "Pendientes (más oscuro cuanto más empinado)",
            "sepia": "Mapa antiguo en sepia",
            "nieve": "Relieve blanco (maqueta de yeso)"}


def _rampa(t, puntos):
    """Color (float 0..255) a lo largo de t (0..1) entre los puntos [(t, (r, g, b)), …]."""
    xs = np.array([p[0] for p in puntos]); cs = np.array([p[1] for p in puntos], np.float32)
    return np.stack([np.interp(t, xs, cs[:, k]) for k in range(3)], -1).astype(np.float32)


def colorear(z, cs, limites, paleta="milos", escala="pais", azimut=315, exag=1.0, fuerza=1.0, estilo="milos"):
    """RGB (float 0..255) del relieve según la textura `estilo` (ver TEXTURAS). En «milos»: tinta según la altura (potencia 0.7, para
    que se note el paso de la llanura a las lomas) por el sombreado, con las sombras algo azuladas y las laderas al sol un poco más
    claras, como el mapa de Milos. La paleta solo cuenta en «milos» y «detalle». fuerza: 0 = sin sombreado."""
    lo, hi = limites
    if escala == "provincia": t = np.clip((z - lo) / max(50.0, hi - lo), 0, 1)
    else: t = np.clip(z / ALTURA_PAIS, 0, 1)
    t = t ** 0.7
    suave = {"detalle": 12.0, "sombreado": 25.0, "nieve": 20.0}.get(estilo, 45.0)      # metros de suavizado de la luz
    s = sombreado(ndi.gaussian_filter(z, max(0.7, suave / cs)), cs, azimut, 45, exag * (1.4 if estilo == "detalle" else 1.0))
    # textura fina del relieve (lo que la luz no marca): z menos su media local, como una oclusión ambiental suave
    oc = z - ndi.gaussian_filter(z, max(2.0, 120.0 / cs)); oc = np.clip(oc / max(1.0, np.percentile(np.abs(oc), 98)), -1, 1)
    s = 1 + fuerza * ((s - 1) + (0.35 if estilo == "detalle" else 0.18) * oc)
    sombra = np.clip(1 - s, 0, 1)[..., None]; luz = np.clip(s - 1, 0, 1)[..., None]
    if estilo == "suizo":                                   # Imhof: llanuras verde gris, alturas claras; sombra azul gris, sol dorado
        col = _rampa(t, [(0, (190, 204, 178)), (0.35, (214, 220, 190)), (0.7, (234, 230, 208)), (1, (250, 248, 240))])
        out = col * (1 - sombra) + np.array([96, 112, 140], np.float32) * sombra * 0.95 + col * sombra * 0.05
        return np.clip(out + (np.array([255, 236, 190], np.float32) - out) * 0.45 * luz, 0, 255)
    if estilo in ("sombreado", "nieve"):
        base = np.array([214, 214, 210] if estilo == "sombreado" else [246, 245, 241], np.float32)
        col = np.broadcast_to(base, z.shape + (3,)).astype(np.float32)
        out = col * (1 - (0.80 if estilo == "sombreado" else 0.55) * sombra)
        if estilo == "nieve": out = out * (1 - sombra + sombra * np.array([0.90, 0.94, 1.04], np.float32))
        return np.clip(out + (255 - out) * 0.35 * luz, 0, 255)
    if estilo == "pendiente":
        gy, gx = np.gradient(ndi.gaussian_filter(z, max(0.7, 30.0 / cs)), cs)
        p = np.clip(np.degrees(np.arctan(np.hypot(gx, gy))) / 40.0, 0, 1)
        col = _rampa(p, [(0, (244, 241, 228)), (0.25, (226, 214, 170)), (0.5, (205, 160, 104)), (0.75, (168, 98, 62)), (1, (110, 52, 40))])
        out = col * (1 - 0.45 * sombra)
        return np.clip(out + (255 - out) * 0.15 * luz, 0, 255)
    if estilo == "sepia":
        col = _rampa(t, [(0, (236, 222, 190)), (0.5, (214, 190, 146)), (1, (176, 140, 98))])
        out = col * (1 - 0.70 * sombra) * (1 - sombra + sombra * np.array([0.92, 0.86, 0.78], np.float32))
        out = out + (np.array([250, 240, 214], np.float32) - out) * 0.30 * luz
        grano = ndi.gaussian_filter(np.random.default_rng(7).normal(0, 1, z.shape).astype(np.float32), 0.8)  # grano del papel
        return np.clip(out * (1 + 0.025 * grano[..., None]), 0, 255)
    L = lut(paleta); col = L[np.round(t * (len(L) - 1)).astype(np.int32)]
    tinte = np.array([0.86, 0.92, 1.05], np.float32)
    out = col * (1 - 0.62 * sombra) * (1 - sombra + sombra * tinte)
    out = out + (255 - out) * 0.22 * luz
    return np.clip(out, 0, 255)


def _ancho_rio(q, u, grosor=1.0):
    """Grosor en px (mapa de ~4000 px de lado) según el caudal medio: escala logarítmica de 0.05 a 150 m³/s, común a todas las provincias."""
    t = np.clip((np.log10(np.maximum(q, 1e-4)) - math.log10(0.03)) / (math.log10(100) - math.log10(0.03)), 0, 1)
    return (1.1 + 12.0 * t ** 1.4) * u * grosor, 0.6 + 0.4 * t


def _ancho_orden(o, u, grosor=1.0, omax=6):
    """Grosor en px (mapa de ~4000 px de lado) según el orden de Strahler: el orden 1 son hilos finos y el mayor orden de la provincia
    (omax, al menos 4) mide unos 12 px, como los ríos grandes del mapa de Milos."""
    o = np.maximum(np.asarray(o, np.float64), 1); t = np.clip((o - 1) / max(3, omax - 1), 0, 1)
    return (2.4 + 10.0 * t ** 1.2) * u * grosor, np.clip(0.9 + 0.1 * t, 0, 1)          # arroyos de orden 1 y 2 bien visibles


def _omax(D):
    return max([int(t[1]) for t in D["rios"]], default=4)


def _ancho(D, valor, u, grosor):
    return _ancho_orden(valor, u, grosor, _omax(D)) if D.get("modo_rios") == "strahler" else _ancho_rio(valor, u, grosor)


def linea_mascara(tam, coords, X0, Y1, m_px, ancho, suave=2):
    """Máscara (0..1) de una sola línea de `ancho` px, con antialias."""
    W, H = tam; s = suave; m = Image.new("L", (W * s, H * s), 0); dr = ImageDraw.Draw(m)
    pts = [((x - X0) / m_px * s, (Y1 - y) / m_px * s) for x, y in hidro.chaikin(np.asarray(coords), 2)]
    dr.line(pts, fill=255, width=max(1, int(round(ancho * s))), joint="curve")
    r = ancho * s / 2
    for x, y in (pts[0], pts[-1]): dr.ellipse([x - r, y - r, x + r, y + r], fill=255)
    return np.asarray(m.resize((W, H), Image.BOX), np.float32) / 255


def agua(tam, D, X0, Y1, m_px, u, grosor=1.0, suave=2, ancho_min=0.0):
    """Máscara (0..1) de ríos y lagos sobre una imagen de tamaño `tam` cuya esquina superior izquierda es (X0, Y1) en UTM.
    Se dibuja `suave` veces más grande y se reduce, para que los bordes salgan con antialias."""
    import shapely
    W, H = tam; s = suave; m = Image.new("L", (W * s, H * s), 0); dr = ImageDraw.Draw(m)
    xy = lambda c: [((x - X0) / m_px * s, (Y1 - y) / m_px * s) for x, y in c]
    for p in D["lagos"]:
        for g in shapely.get_parts(p):
            if g.geom_type != "Polygon" or g.area < (m_px * 1.2) ** 2: continue
            dr.polygon(xy(g.exterior.coords), fill=255)
            for i in g.interiors: dr.polygon(xy(i.coords), fill=0)
    for c, q, a in sorted(D["rios"], key=lambda t: t[1]):                     # de menor a mayor caudal: los grandes quedan encima
        w, al = _ancho(D, q, u, grosor); w = max(float(w), ancho_min)
        pts = xy(hidro.chaikin(c, 2))
        dr.line(pts, fill=int(255 * al), width=max(1, int(round(w * s))), joint="curve")
        if w * s > 3:                                                         # extremos redondeados (que los tramos empalmen sin cortes)
            r = w * s / 2
            for x, y in (pts[0], pts[-1]): dr.ellipse([x - r, y - r, x + r, y + r], fill=int(255 * al))
    return np.asarray(m.resize((W, H), Image.BOX), np.float32) / 255


def textura(D, lado, paleta="milos", escala="pais", azimut=315, exag=1.0, fuerza=1.0, grosor=1.0, extender=0, resaltar=True, ancho_min=0.0,
            estilo="milos"):
    """Mapa (RGBA) de la provincia a `lado` px: relieve sombreado + ríos y lagos. extender > 0: los colores siguen `extender` px fuera
    del límite (paredes del 3D). Devuelve (imagen, m/px)."""
    z, frac, cs = _a_tamano(D, lado)
    rgb = colorear(z, cs, D["limites"], paleta, escala, azimut, exag, fuerza, estilo)
    if D["rios"] or D["lagos"]:
        a = agua((z.shape[1], z.shape[0]), D, D["R"]["X0"], D["R"]["Y1"], cs, max(z.shape) / 4000.0, grosor, ancho_min=ancho_min)
        if extender: a = a * np.clip((frac - 0.35) / 0.3, 0, 1)                 # las paredes del 3D sin rayas azules de los ríos de frontera
        a = a[..., None]
        rgb = rgb * (1 - a) + np.array(AGUA, np.float32) * a
    if resaltar and D.get("principal") is not None:                          # el río principal, en un azul más claro
        u = max(z.shape) / 4000.0; vmax = max(t[1] for t in D["rios"]) if D["rios"] else 1
        w = float(_ancho(D, vmax, u, grosor)[0]) * 0.75 + 1.2 * u
        for ln in D.get("secundarios") or []:
            a = linea_mascara((z.shape[1], z.shape[0]), ln, D["R"]["X0"], D["R"]["Y1"], cs, max(w * 0.6, ancho_min))
            if extender: a = a * np.clip((frac - 0.35) / 0.3, 0, 1)
            rgb = rgb * (1 - a[..., None]) + np.array(SECUNDARIO, np.float32) * a[..., None]
        a = linea_mascara((z.shape[1], z.shape[0]), D["principal"], D["R"]["X0"], D["R"]["Y1"], cs, w)
        if extender: a = a * np.clip((frac - 0.35) / 0.3, 0, 1)
        rgb = rgb * (1 - a[..., None]) + np.array(PRINCIPAL, np.float32) * a[..., None]
    alfa = np.clip(ndi.maximum_filter(frac, size=2 * int(extender) + 1), 0, 1) if extender else frac
    img = np.dstack([np.clip(rgb, 0, 255).astype(np.uint8), (alfa * 255).astype(np.uint8)])
    return Image.fromarray(img, "RGBA"), cs


# ---------------------------------------------------------------- composición (como el «Hydrologic map» de Milos)
def _valores_leyenda(leyenda):
    u, grosor, modo, vals = leyenda
    if modo == "strahler": return "Orden de Strahler", list(vals)
    return "Caudal medio (m³/s)", [1, 10, 50]


def _leyenda_caudal(dr, x, y, S, leyenda, tinta, fuentes_):
    """Leyenda opcional: grosores de río con su caudal medio o su orden de Strahler."""
    ft, fl = fuentes_
    u, grosor, modo, vals_ = leyenda
    titulo, vals = _valores_leyenda(leyenda)
    omax = max(vals_) if vals_ else 6
    dr.text((x, y), titulo, font=ft, fill=tinta, anchor="ls")
    for k, q in enumerate(vals):
        w, _ = (_ancho_orden(q, u, grosor, omax) if modo == "strahler" else _ancho_rio(q, u, grosor)); w = float(w); yy = y + (55 + 62 * k) * S
        dr.line([(x, yy), (x + 150 * S, yy)], fill=AGUA, width=max(1, int(round(w))))
        dr.text((x + 180 * S, yy), f"{q:g}", font=fl, fill=tinta, anchor="lm")


def componer(mapa, titulo, nombre, pie, fondo=None, encima=None, leyenda=None, perfil=None, sub=None):
    """Lienzo final: `mapa` (RGBA) sobre fondo crema, título arriba a la izquierda (la provincia en versales, con una línea de título
    encima solo si se da `titulo`) y créditos abajo a la izquierda, como el mapa de Milos. Si el mapa ocupa esas esquinas, se abre sitio arriba o abajo.
    sub: línea pequeña bajo el nombre (p. ej. las provincias que cubre una cuenca); se parte en varias líneas si es larga."""
    Tm = tema(fondo); FON, TIN, SUA = Tm["fondo"], Tm["tinta"], Tm["suave"]
    mw, mh = mapa.size; S = max(mw, mh) / 4000.0
    al = np.asarray(mapa)[..., 3] > 60
    pad = int(230 * S)
    f1, f2 = fuente("Serif", 120 * S), fuente("SerifBold", 190 * S)
    tmp = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    fs = fuente("Serif", 58 * S); subl = []
    if sub:
        tope = max(tmp.textlength(nombre, font=f2), 0.85 * mw)
        for renglon in sub.split("\n"):                      # cada renglón empieza línea nueva; los largos se parten en los « · »
            nuevo = True
            for parte in renglon.split(" · "):
                if subl and not nuevo and tmp.textlength(subl[-1] + " · " + parte, font=fs) <= tope: subl[-1] += " · " + parte
                else: subl.append(parte)
                nuevo = False
    tw = int(max([tmp.textlength(titulo, font=f1), tmp.textlength(nombre, font=f2)] + [tmp.textlength(l, font=fs) for l in subl])) + int(40 * S)
    d1 = int(140 * S) if titulo else 0                                  # sin título, el nombre sube a la primera línea
    th = int(360 * S) - int(140 * S) + d1 + int(80 * S) * len(subl)
    fp = fuente("Serif", 46 * S); lineas = pie.split("\n")
    pw = int(max(tmp.textlength(l, font=fp) for l in lineas)) + int(40 * S); ph = int(70 * S * len(lineas)) + int(30 * S)
    lw = int(560 * S) if leyenda else 0; lh = int((80 + 62 * len(_valores_leyenda(leyenda)[1])) * S) if leyenda else 0
    banda = 0
    if perfil is not None:                                   # perfil (y leyenda) en una franja bajo el mapa, encima de los créditos
        banda = max(perfil.height, lh) + int(60 * S)
    libre = lambda x0, y0, x1, y1: (x1 <= x0 or y1 <= y0) or float(al[max(0, y0):max(0, y1), max(0, x0):max(0, x1)].mean()) < 0.004
    top_extra = 0 if libre(0, 0, tw, th) else th
    bot_extra = (banda + ph) if banda else (0 if libre(0, mh - ph, pw, mh) else ph)
    der_extra = 0 if (not leyenda or banda or libre(mw - lw, mh - lh - ph, mw, mh)) else lw
    CW, CH = pad + mw + pad + der_extra, pad + top_extra + mh + bot_extra + pad
    if perfil is not None: CW = max(CW, 2 * pad + perfil.width + (lw + int(80 * S) if leyenda else 0))
    img = Image.new("RGBA", (CW, CH), FON + (255,)); ox, oy = pad, pad + top_extra
    img.alpha_composite(mapa, (ox, oy))
    if encima is not None: img.alpha_composite(encima, (ox, oy))
    if perfil is not None: img.alpha_composite(perfil, (CW - pad - perfil.width, oy + mh + int(60 * S)))
    img = img.convert("RGB"); dr = ImageDraw.Draw(img)
    ty = pad + int(20 * S)
    if titulo: dr.text((pad, ty), titulo, font=f1, fill=TIN, anchor="lt")
    dr.text((pad, ty + d1), nombre, font=f2, fill=TIN, anchor="lt")
    for k, l in enumerate(subl): dr.text((pad, ty + d1 + int(220 * S) + int(80 * S) * k), l, font=fs, fill=SUA, anchor="lt")
    yb = CH - pad + int(60 * S) - int(70 * S) * (len(lineas) - 1)
    for k, l in enumerate(lineas): dr.text((pad, yb + int(70 * S) * k), l, font=fp if k else fuente("SerifBold", 46 * S), fill=SUA if k else TIN, anchor="ls")
    if leyenda:
        fl_ = (fuente("Serif", 48 * S), fuente("Serif", 44 * S))
        if banda: _leyenda_caudal(dr, pad + int(10 * S), oy + mh + int(60 * S) + int(50 * S), S, leyenda, TIN, fl_)
        else: _leyenda_caudal(dr, CW - pad - lw + int(40 * S), CH - pad - lh + int(40 * S) + (0 if bot_extra else -ph), S, leyenda, TIN, fl_)
    return img


PICOS_DEM = "terrarium"                                                   # DEM de las alturas de los picos, sea cual sea el del relieve


def altura_dem(D, trabajo="trabajo_hidro", radio=1000.0, fuente=PICOS_DEM):
    """altura(x, y) -> metros (o None): lo más alto del DEM `fuente` (AWS Terrarium por defecto, aunque el relieve use otro DEM) a menos de
    `radio` m del punto UTM (la cumbre junto al pico de GeoNames, cuya posición suele estar corrida cientos de metros de la cima);
    altura.cumbre(x, y) -> (metros, x, y) da además dónde está esa cumbre, para poner ahí el triángulo. Así la altitud de los picos sale
    siempre del mismo DEM y no de GeoNames. Ese DEM se lee en la rejilla del mapa solo si hace falta (la primera vez que se pide un pico)."""
    R = D["R"]; c = {}
    r = max(1, int(round(radio / R["RES"])))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]; disco = (xx * xx + yy * yy) <= r * r

    def rejilla_z():
        if "z" not in c:
            if D.get("dem") == fuente: c["z"] = D["z"]
            else:
                try: c["z"] = np.asarray(rl.dem(R, fuente, trabajo, D["nombre"]), np.float32)
                except Exception as e:
                    print(f"  (alturas de picos: no se pudo leer {rl.nombre_dem(fuente)}: {repr(e)[:80]}; se usa el DEM del relieve)"); c["z"] = D["z"]
        return c["z"]

    def cumbre(x, y):
        z = rejilla_z()
        cx = int((x - R["X0"]) / R["RES"]); cy = int((R["Y1"] - y) / R["RES"])
        if not (0 <= cx < z.shape[1] and 0 <= cy < z.shape[0]): return None
        ya, xa = max(0, cy - r), max(0, cx - r)
        v = z[ya:cy + r + 1, xa:cx + r + 1]
        m = disco[ya - (cy - r):ya - (cy - r) + v.shape[0], xa - (cx - r):xa - (cx - r) + v.shape[1]] & np.isfinite(v)
        if not m.any(): return None
        i, j = np.unravel_index(np.argmax(np.where(m, v, -np.inf)), v.shape)
        return float(v[i, j]), R["X0"] + (xa + j + 0.5) * R["RES"], R["Y1"] - (ya + i + 0.5) * R["RES"]

    def altura(x, y):
        c_ = cumbre(x, y); return c_[0] if c_ else None
    altura.cumbre = cumbre
    return altura


def dibujar_nacientes(img, D, P, u, fnt, ocupado=None):
    """Marca dónde nace cada río principal (círculo azul) con su altura. P(x, y) -> (px, py) en `img` (2D o render 3D).
    ocupado: lista compartida de cajas de rótulos y marcas (se amplía), para que los picos y pueblos no se encimen con las nacientes."""
    if not D.get("nacientes"): return img
    capa = Image.new("RGBA", img.size, (0, 0, 0, 0)); dr = ImageDraw.Draw(capa)
    azul = tuple(int(c * 0.8) for c in PRINCIPAL) + (255,)
    ocupado = ocupado if ocupado is not None else []
    for n in D["nacientes"]:
        px, py = P(n["x"], n["y"])
        if not (0 <= px < img.width and 0 <= py < img.height): continue
        alt = fmt_alt(n["altura"], n.get("fija", False))
        t = f"{'nace' if n['nace'] else 'entra'} a {alt}"
        if n["nombre"]: t = f"{n['nombre']} · {t}"
        elif n["principal"]: t = f"Río principal · {t}"
        fo = fnt(n["principal"], (56 if n["principal"] else 48) * u)
        r = (17 if n["principal"] else 13) * u
        bm = (px - r - 4 * u, py - r - 4 * u, px + r + 4 * u, py + r + 4 * u)       # la marca: se registra tras poner su rótulo
        dr.ellipse([px - r, py - r, px + r, py + r], fill=(255, 255, 255, 255))
        dr.ellipse([px - 0.72 * r, py - 0.72 * r, px + 0.72 * r, py + 0.72 * r], fill=azul)
        dr.ellipse([px - 0.28 * r, py - 0.28 * r, px + 0.28 * r, py + 0.28 * r], fill=(255, 255, 255, 255))
        sw = max(2, int(fo.size * 0.12))
        for lado in ("der", "izq", "arr", "aba"):
            d = r + 12 * u
            xy, anc = {"der": ((px + d, py), "lm"), "izq": ((px - d, py), "rm"), "arr": ((px, py - d), "md"), "aba": ((px, py + d), "ma")}[lado]
            b = dr.textbbox(xy, t, font=fo, anchor=anc, stroke_width=sw); b = (b[0] - 4 * u, b[1] - 4 * u, b[2] + 4 * u, b[3] + 4 * u)
            if b[0] >= 0 and b[2] <= img.width and b[1] >= 0 and b[3] <= img.height and \
               all(b[2] < o[0] or b[0] > o[2] or b[3] < o[1] or b[1] > o[3] for o in ocupado):
                ocupado.append(b); dr.text(xy, t, font=fo, fill=azul, anchor=anc, stroke_width=sw, stroke_fill=(255, 255, 255, 235)); break
        ocupado.append(bm)
    return Image.alpha_composite(img.convert("RGBA"), capa)


def dibujar_perfil(D, ancho_px, alto_px, fondo=None, transparente=True):
    """Perfil longitudinal del río principal (matplotlib) como imagen RGBA de ancho_px × alto_px, con las fuentes y colores del mapa."""
    import io
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm
    km, z, zc = D["perfil"]
    Tm = tema(fondo); tin = tuple(c / 255 for c in Tm["tinta"]); sua = tuple(c / 255 for c in Tm["suave"])
    azul = tuple(c / 255 for c in PRINCIPAL)
    dpi = 100; S = alto_px / 600.0
    fr = fm.FontProperties(fname=os.path.join(AQUI, "fuentes", FUENTES["Serif"]))
    fb = fm.FontProperties(fname=os.path.join(AQUI, "fuentes", FUENTES["SerifBold"]))
    fig = plt.figure(figsize=(ancho_px / dpi, alto_px / dpi), dpi=dpi)
    ax = fig.add_axes([0.10, 0.19, 0.87, 0.56])
    if transparente: ax.patch.set_alpha(0.0)
    else: ax.set_facecolor(tuple(c / 255 for c in Tm["fondo"]))
    base = min(0.0, float(zc.min())) if zc.min() < 50 else float(zc.min()) * 0.9
    ax.fill_between(km, base, zc, color=azul, alpha=0.16, lw=0)
    ax.plot(km, z, color=sua, lw=0.8 * S, alpha=0.7)
    ax.plot(km, zc, color=azul, lw=2.6 * S)
    nace = D.get("nace_principal", True)
    z0 = float(D["altura_naciente"]) if D.get("altura_naciente") is not None else float(zc[0])     # la naciente: fija o del DEM
    t0 = fmt_alt(z0, D.get("altura_naciente") is not None)
    ax.scatter([0], [z0], s=(13 * S) ** 2, color=azul, edgecolor="white", linewidth=2 * S, zorder=5, clip_on=False)
    amb = D.get("ambito", "provincia")
    ax.annotate(f"{'naciente' if nace else 'entra a la ' + amb}: {t0}", (0, z0),
                xytext=(16 * S, 2 * S), textcoords="offset points", fontproperties=fb, fontsize=19 * S, color=azul, va="center")
    ax.set_xlim(0, float(km[-1])); ax.set_ylim(base, float(max(z.max(), zc.max(), z0)) * 1.06 + 1)
    for lado in ("top", "right"): ax.spines[lado].set_visible(False)
    for lado in ("left", "bottom"): ax.spines[lado].set_color(sua); ax.spines[lado].set_linewidth(0.9 * S)
    ax.tick_params(colors=sua, width=0.9 * S, length=4 * S, labelsize=19 * S)
    for t in ax.get_xticklabels() + ax.get_yticklabels(): t.set_fontproperties(fr); t.set_fontsize(19 * S); t.set_color(tin)
    ax.set_xlabel("Distancia desde la naciente (km)", fontproperties=fr, fontsize=21 * S, color=tin)
    ax.set_ylabel("Altura (m)", fontproperties=fr, fontsize=21 * S, color=tin)
    ax.grid(axis="y", color=sua, alpha=0.25, lw=0.6 * S)
    nom = D.get("nombre_principal")
    pend = (z0 - zc[-1]) / max(1e-6, km[-1] * 1000) * 100
    fig.text(0.10, 0.95, "Perfil longitudinal " + nr.titulo(nom), fontproperties=fb, fontsize=30 * S, color=tin, va="top")
    fig.text(0.10, 0.86, f"{km[-1]:.1f} km {'dentro de la provincia' if amb == 'provincia' else 'en la cuenca'} · {'nace' if nace else 'entra'} a {t0} y sale a {zc[-1]:,.0f} m · pendiente media {pend:.1f} %".replace(",", " "),
             fontproperties=fr, fontsize=20 * S, color=sua, va="top")
    buf = io.BytesIO()
    if transparente: fig.savefig(buf, format="png", dpi=dpi, transparent=True)
    else: fig.savefig(buf, format="png", dpi=dpi, facecolor=tuple(c / 255 for c in Tm["fondo"]))
    plt.close(fig); buf.seek(0)
    return Image.open(buf).convert("RGBA")


def exportar_perfil(D, base, fondo=None):
    """Guarda el perfil como imagen aparte (_perfil.png) y como tabla (_perfil.csv). Devuelve las dos rutas."""
    km, z, zc = D["perfil"]
    png = base + "_perfil.png"; dibujar_perfil(D, 2400, 1100, fondo, transparente=False).convert("RGB").save(png)
    csv = base + "_perfil.csv"
    with open(csv, "w", encoding="utf-8") as f:
        f.write("distancia_km,altura_dem_m,altura_corregida_m\n")
        for a, b, c in zip(km, z, zc): f.write(f"{a:.3f},{b:.1f},{c:.1f}\n")
    return [png, csv]


def _textos(D, titulo, nombre, autor, extras=()):
    titulo = "" if titulo is None else titulo                           # sin título arriba: solo el nombre (se puede escribir uno en el panel)
    if nombre is None: nombre = (rl.bonito(D["provincia"]) if D.get("ambito", "provincia") == "provincia" else D["provincia"]).upper()
    datos = []
    if D["fuente_rios"]: datos.append(hidro.CREDITOS[D["fuente_rios"]])
    if D["fuente_lagos"] and D["lagos"]: datos.append(hidro.CREDITOS[D["fuente_lagos"]])
    datos.append("relieve: " + rl.nombre_dem(D["dem"])); datos += list(extras); datos.append(f"límite: {rl.FUENTE_LIMITE}" if D.get("ambito", "provincia") == "provincia" else "límite de la cuenca: capa propia")
    pie = " | ".join([a for a in (autor, rl.INSPIRACION) if a]) + "\nDatos: " + "; ".join(datos)
    return titulo, nombre, pie


# ---------------------------------------------------------------- 3D
def _malla(D, max_vertices=None):
    max_vertices = max_vertices or MAX_VERTICES; R = D["R"]; f = math.sqrt(max_vertices / (R["W"] * R["H"]))
    wm = max(2, int(round((R["W"] - 1) * min(f, 3.0))) + 1)
    hm = max(2, int(round((R["H"] - 1) * (wm - 1) / (R["W"] - 1))) + 1)
    rr, cc_ = np.meshgrid(np.linspace(0, R["H"] - 1, hm), np.linspace(0, R["W"] - 1, wm), indexing="ij")
    csx = (R["W"] - 1) * R["RES"] / (wm - 1); csy = (R["H"] - 1) * R["RES"] / (hm - 1)
    zs = ndi.gaussian_filter(D["z"], 1.0)
    z = ndi.map_coordinates(zs, [rr, cc_], order=1, mode="nearest").astype(np.float32)
    fr = ndi.map_coordinates(D["frac"], [rr, cc_], order=1, mode="nearest").astype(np.float32)
    return z, fr, csx, csy


def mapa_3d(D, trabajo, paleta="milos", escala="pais", azimut=315, exag=1.0, grosor=1.0, lado_textura=4000, ancho=1800, muestras=16, gpu=False,
            blender=None, factor=1.0, phi=70, luz="sol", hdri=None, hdri_fuerza=1.2, render_existente=None, resaltar=True, estilo="milos"):
    """Render de Blender (Cycles) del relieve con los ríos y lagos pegados como textura (como plot_3d + render_highquality de rayshader en
    3d-river-maps de Milos). La textura lleva un sombreado suave (la luz de Blender pone el resto). factor: multiplica la exageración
    automática; phi: inclinación de la cámara (90 = cenital); luz: "sol" (desde el azimut) o "hdri" (estudio de Poly Haven, como Milos).
    Devuelve (RGBA recortado, m/px, función UTM (x, y) -> píxel del recorte)."""
    carp = os.path.abspath(os.path.join(trabajo, D["nombre"] + "_bl")); os.makedirs(carp, exist_ok=True)
    R = D["R"]; lo, hi = D["limites"]
    z, fr, csx, csy = _malla(D); dentro = fr > 0.5
    Lm = max(R["W"], R["H"]) * R["RES"]
    ex = float(np.clip(0.08 * Lm / max(100.0, hi - lo), 1.0, 25.0)) * factor
    base = lo - 0.04 * max(100.0, hi - lo)
    hz = np.where(dentro, z, base); hz = ((hz - base) * ex).astype(np.float32)
    np.save(f"{carp}/height.npy", hz)
    ext = max(2, int(round(2.5 * max(csx, csy) / (Lm / lado_textura))))
    # en el render la textura se reduce (lado_textura -> ~ancho px): que ningún arroyo quede por debajo de ~1.3 px del render
    tex, cs_t = textura(D, lado_textura, paleta, escala, azimut, exag, 0.45, grosor, extender=ext, resaltar=resaltar,
                        ancho_min=1.3 * lado_textura / max(1, ancho) * grosor, estilo=estilo)
    tex.save(f"{carp}/color.png")
    hm, wm = hz.shape; sp, cp = math.sin(math.radians(phi)), math.cos(math.radians(phi))
    zona = ndi.binary_dilation(dentro, iterations=2)
    yy = (hm - 1 - np.arange(hm))[:, None] * csy; xx = np.arange(wm)[None, :] * csx
    sy = yy * sp + hz * cp
    xs_z = np.broadcast_to(xx, hz.shape)[zona]; sy_z = sy[zona]
    sx0, sx1 = float(xs_z.min()), float(xs_z.max()); sy0, sy1 = float(sy_z.min()), float(sy_z.max())
    sy0 -= 0.02 * (sy1 - sy0); mrg = 0.04 * max(sx1 - sx0, sy1 - sy0)
    FW, FH = (sx1 - sx0) + 2 * mrg, (sy1 - sy0) + 2 * mrg
    rx = int(ancho) if FW >= FH else int(round(ancho * FW / FH)); ry = int(round(rx * FH / FW))
    cxs, cys = (sx0 + sx1) / 2, (sy0 + sy1) / 2; m_px = FW / rx
    if luz == "hdri" and not hdri: hdri = bajar_hdri(trabajo)
    print(f"3D: exageración ×{ex:.1f}, cámara a {phi:g}°; luz: {'HDRI ' + os.path.basename(hdri) if hdri else f'sol desde {azimut:g}°'}; "
          f"malla {wm}×{hm}; render {rx}×{ry} px, {muestras} muestras")
    out_png = f"{carp}/render.png"
    par = dict(carpeta=carp, salida=out_png, csx=csx, csy=csy, muestras=muestras, gpu=gpu, suave=True, suelo_z=-0.002 * Lm,
               azimut=azimut, elevacion_sol=40, sol=3.0, ambiente=0.65, rugosidad=0.95, especular=0.02,
               camara=dict(phi=phi, ortho=max(FW, FH), cx=cxs, cy=cys, distancia=4 * Lm + 10 * float(hz.max()), rx=rx, ry=ry))
    if hdri: par.update(hdri=hdri, hdri_fuerza=hdri_fuerza, hdri_giro=90)
    json.dump(par, open(f"{carp}/params.json", "w"))
    if render_existente: out_png = render_existente
    else:
        r = subprocess.run(_comando_blender(f"{carp}/params.json", blender), capture_output=True, text=True)
        if r.returncode or not os.path.exists(out_png):
            print(r.stdout[-1500:], r.stderr[-2500:]); raise SystemExit("falló el render de Blender")
        informar_dispositivo(r.stdout, gpu)
    rimg = Image.open(out_png).convert("RGBA")
    a = np.asarray(rimg).copy(); al = a[..., 3].astype(np.float32) / 255; hh, ww = al.shape; m = int(0.04 * max(hh, ww))
    ramp = lambda n: np.clip(np.minimum(np.arange(n), np.arange(n)[::-1]) / max(1, m), 0, 1) ** 2
    al = np.where(al > 0.95, al, np.clip((al - 0.012) / 0.988, 0, 1) * ramp(hh)[:, None] * ramp(ww)[None, :])
    a[..., 3] = (al * 255).astype(np.uint8)
    ys_, xs_ = np.nonzero(al > 0.03); mg = int(0.01 * max(hh, ww)); oy = ox = 0
    if len(xs_):
        oy, ox = max(0, ys_.min() - mg), max(0, xs_.min() - mg)
        a = a[oy:ys_.max() + mg + 1, ox:xs_.max() + mg + 1]
    Xc0 = R["X0"] + R["RES"] / 2; Yc_top = R["Y1"] - R["RES"] / 2; Yc_bot = Yc_top - (hm - 1) * csy
    zfun = lambda X, Y: float(ndi.map_coordinates(hz, [[(Yc_top - Y) / csy], [(X - Xc0) / csx]], order=1, mode="nearest")[0])

    def proyectar(X, Y):
        x, y = X - Xc0, Y - Yc_bot; s_y = y * sp + zfun(X, Y) * cp
        return (x - (cxs - FW / 2)) / m_px - ox, ((cys + FH / 2) - s_y) / m_px - oy
    return Image.fromarray(a, "RGBA"), m_px, proyectar


# ---------------------------------------------------------------- exportación
def exportar_agua(D, archivo):
    """GeoPackage con los ríos (capa «rios»: caudal_m3s, cuenca_km2) y lagos (capa «lagos») dibujados, en EPSG:32619."""
    import shapely
    from pyogrio.raw import write
    if os.path.exists(archivo): os.remove(archivo)
    hecho = False
    if D["rios"]:
        g = np.array([shapely.to_wkb(shapely.LineString(c)) for c, q, a in D["rios"]], dtype=object)
        if D.get("modo_rios") == "strahler":
            datos, campos = [np.array([q for _, q, _ in D["rios"]], np.int32), np.array([a for _, _, a in D["rios"]], np.float64).round(3)], ["strahler", "longitud_km"]
        else:
            datos, campos = [np.array([q for _, q, _ in D["rios"]], np.float64).round(3), np.array([a for _, _, a in D["rios"]], np.float64).round(2)], ["caudal_m3s", "cuenca_km2"]
        write(archivo, geometry=g, field_data=datos, fields=campos, geometry_type="LineString", crs=f"EPSG:{rl.EPSG}", driver="GPKG", layer="rios"); hecho = True
    if D.get("principal") is not None:
        write(archivo, geometry=np.array([shapely.to_wkb(shapely.LineString(D["principal"]))], dtype=object),
              field_data=[np.array([D.get("nombre_principal") or ""], dtype=object), np.array([round(shapely.LineString(D["principal"]).length / 1000, 3)])],
              fields=["nombre", "longitud_km"], geometry_type="LineString", crs=f"EPSG:{rl.EPSG}", driver="GPKG", layer="rio_principal", append=hecho); hecho = True
    if D.get("nacientes"):
        N = D["nacientes"]
        write(archivo, geometry=np.array([shapely.to_wkb(shapely.Point(n["x"], n["y"])) for n in N], dtype=object),
              field_data=[np.array([n["nombre"] or "" for n in N], dtype=object), np.array([round(n["altura"], 1) for n in N]),
                          np.array([1 if n["nace"] else 0 for n in N], np.int32), np.array([1 if n["principal"] else 0 for n in N], np.int32),
                          np.array([n["km"] for n in N])],
              fields=["nombre", "altura_m", "nace_aqui", "principal", "km_dentro"], geometry_type="Point", crs=f"EPSG:{rl.EPSG}",
              driver="GPKG", layer="nacientes", append=hecho); hecho = True
    if D["lagos"]:
        polis = [q for p in D["lagos"] for q in shapely.get_parts(p) if q.geom_type == "Polygon"]
        if polis:
            write(archivo, geometry=np.array([shapely.to_wkb(shapely.MultiPolygon([q])) for q in polis], dtype=object),
                  field_data=[np.array([q.area / 1e6 for q in polis]).round(4)], fields=["area_km2"], geometry_type="MultiPolygon",
                  crs=f"EPSG:{rl.EPSG}", driver="GPKG", layer="lagos", append=hecho); hecho = True
    return archivo if hecho else None


# ---------------------------------------------------------------- todo junto
def generar(provincia, tipo="2d", dem="terrarium", res=None, rios="densa", lagos="hydrolakes", min_cuenca=None, paleta="milos", escala="pais",
            azimut=315, exag=1.0, grosor=1.0, titulo=None, nombre=None, autor=None, fondo=None, leyenda=False, lado=4000, ancho=1800,
            muestras=16, gpu=False, blender=None, factor=1.0, phi=70, luz="sol", carpeta="salidas_hidro", trabajo="trabajo_hidro", exportar=True,
            progreso=None, mostrar=True, pueblos=0, picos=0, montanas=0, carpeta_datos="datos_capas", red_densa=None, orden_min=1,
            perfil=True, resaltar=True, nombre_rio=None, nacientes=1, estilo="milos", cuenca=None, cuencas=None, cubre=True, hueco=75.0,
            altura_naciente=None):
    """Genera el mapa hidrológico de la provincia (o de la cuenca completa `cuenca` del archivo `cuencas`, ver cuencas.lista) y devuelve [imagen, GeoTIFF del DEM recortado, GeoPackage de ríos y lagos].
    tipo: "2d" (rápido, sin Blender) o "3d" (Blender/Cycles). dem: "terrarium" (AWS, como Milos), "cop30", "gem15" o GeoTIFF propios.
    rios: "hydrorivers" (HydroSHEDS; si no responde, se usa "dem"), "dem" (red derivada del relieve) o None. lagos: "hydrolakes", "osm" o None.
    min_cuenca: km² mínimos de cuenca de un tramo para dibujarlo (None: todos; HydroRIVERS empieza en 10 km² y la red del relieve en 2 km²). paleta: ver PALETAS (solo en las texturas «milos» y «detalle»). estilo: textura del relieve, ver TEXTURAS. escala: "pais"
    (misma tinta para la misma altura en todas las provincias) o "provincia" (de su mínimo a su máximo). exag: exageración del sombreado.
    grosor: multiplica el grosor de los ríos. titulo / nombre: línea opcional sobre el nombre (vacía por defecto) y el nombre (la provincia o la cuenca).
    Solo 3D: factor (exageración del relieve), phi (inclinación de la cámara), luz ("sol" o "hdri"). Capas: pueblos, picos, montanas (cuántos).
    rios="densa": red densa propia (red_densa = enlace de Drive o ruta), grosor según el orden de Strahler, solo desde orden_min.
    hueco: con la red densa, completa los tramos rotos (huecos de hasta esos metros) uniéndolos al río al que llegan; 0 no los toca.
    cubre: con una cuenca, escribe en pequeño bajo el título su área y qué provincias cubre (y qué parte de la cuenca cae en cada una).
    perfil: añade bajo el mapa el perfil longitudinal del río principal (y lo guarda aparte en PNG y CSV); resaltar: lo pinta en azul claro.
    altura_naciente: metros que se rotulan en la naciente del río principal (None: la del DEM, o la de NACIENTES_FIJAS, p. ej. el Ozama 462.98 m)."""
    P = progreso or (lambda f, t="": None)
    autor = autor or rl.AUTOR
    os.makedirs(carpeta, exist_ok=True)
    D = preparar(provincia, dem, res, rios, lagos, min_cuenca, trabajo, P, red_densa, orden_min, principal=bool(perfil or resaltar or nacientes),
                 carpeta_datos=carpeta_datos, nombre_rio=nombre_rio, nacientes=nacientes, cuenca=cuenca, cuencas=cuencas, hueco=hueco,
                 altura_naciente=altura_naciente)
    hay = bool(pueblos or picos or montanas)
    fnt = lambda negrita, px: fuente("Medium" if negrita else "Regular", px)
    extras = ["nombres de poblados y cimas: GeoNames (alturas: DEM)"] if hay else []
    if tipo == "2d":
        P(0.45, "Sombreando el relieve y dibujando ríos y lagos…")
        mapa, m_px = textura(D, lado, paleta, escala, azimut, exag, 1.0, grosor, resaltar=resaltar, estilo=estilo)
        encima = Image.new("RGBA", mapa.size, (0, 0, 0, 0)); ocup = []           # un solo registro de rótulos: nada se encima
        if D.get("nacientes"):
            X0, Y1 = D["R"]["X0"], D["R"]["Y1"]
            encima = dibujar_nacientes(encima, D, lambda x, y: ((x - X0) / m_px, (Y1 - y) / m_px), max(mapa.size) / 4000.0, fnt, ocup)
        if hay:
            P(0.80, "Dibujando pueblos, picos y montañas…")
            encima = cc.dibujar(encima, D["geom"], D["R"]["X0"], D["R"]["Y1"], m_px, max(mapa.size) / 4000.0, fnt,
                                carpeta_datos, D["nombre"], pueblos, picos, montanas, False, False, altura=altura_dem(D, trabajo), ocupado=ocup)
        u_ley = max(mapa.size) / 4000.0
        sal = os.path.join(carpeta, f"hidro_{D['nombre']}_2d.png")
    else:
        P(0.45, "Preparando la textura y renderizando con Blender (GPU)…" if gpu else "Preparando la textura y renderizando con Blender…")
        lt = max(lado, 2 * ancho)
        mapa, m_px, proyectar = mapa_3d(D, trabajo, paleta, escala, azimut, exag, grosor, lado_textura=lt, ancho=ancho, muestras=muestras,
                                        gpu=gpu, blender=blender, factor=factor, phi=phi, luz=luz, resaltar=resaltar, estilo=estilo)
        encima = Image.new("RGBA", mapa.size, (0, 0, 0, 0)); ocup = []           # un solo registro de rótulos: nada se encima
        if D.get("nacientes"):
            encima = dibujar_nacientes(encima, D, proyectar, max(mapa.size) / 4000.0, fnt, ocup)
        if hay:
            P(0.85, "Dibujando pueblos, picos y montañas sobre el render…")
            encima = cc.dibujar(encima, D["geom"], 0, 0, m_px, max(mapa.size) / 4000.0, fnt, carpeta_datos,
                                D["nombre"], pueblos, picos, montanas, False, False, que="rotulos", proyectar=proyectar, altura=altura_dem(D, trabajo),
                                ocupado=ocup)
        u_ley = D["R"]["RES"] * max(D["R"]["W"], D["R"]["H"]) / (4000.0 * m_px)          # grosor de los ríos en px del render
        sal = os.path.join(carpeta, f"hidro_{D['nombre']}_3d.png")
    P(0.90, "Componiendo título y créditos…")
    if not os.path.exists(os.path.join(carpeta_datos, "DO.txt")): extras = []       # GeoNames no se pudo bajar: no se acredita
    t, n, pie = _textos(D, titulo, nombre, autor, extras)
    ley = None
    if leyenda and D["rios"]:
        vals = sorted({int(t[1]) for t in D["rios"]}) if D.get("modo_rios") == "strahler" else None
        if vals and len(vals) > 6: vals = sorted(set(np.linspace(vals[0], vals[-1], 6).round().astype(int).tolist()))
        ley = (u_ley, grosor, D.get("modo_rios"), vals)
    pimg = None
    if perfil and D.get("perfil") is not None:
        S = max(mapa.size) / 4000.0
        pimg = dibujar_perfil(D, int(2300 * S), int(950 * S), fondo)
    img = componer(mapa, t, n, pie, fondo, encima, ley, pimg, sub=(D.get("cubre") if cubre else None))
    img.save(sal, optimize=True); print("listo:", sal, img.size)
    arch = [sal]
    if exportar:
        P(0.95, "Guardando el GeoTIFF del DEM y los ríos y lagos en GeoPackage…")
        base = os.path.splitext(sal)[0]
        arch.append(rl.exportar_dem(D["z"], D["dentro"], D["R"], base + "_dem.tif"))
        try:
            g = exportar_agua(D, base + "_agua.gpkg")
            if g: arch.append(g)
        except Exception as e:
            print("  (no se pudieron guardar los ríos y lagos:", repr(e)[:150], ")")
        if D.get("perfil") is not None:
            try: arch += exportar_perfil(D, base, fondo)
            except Exception as e: print("  (no se pudo guardar el perfil:", repr(e)[:150], ")")
    if mostrar:
        try:
            from IPython.display import display; display(img.resize((img.width // 4, img.height // 4), Image.LANCZOS))
        except Exception: pass
    P(1.0, "Listo"); return arch


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("provincia", nargs="?", default=""); ap.add_argument("--tipo", default="2d", choices=["2d", "3d"])
    ap.add_argument("--dem", default="terrarium"); ap.add_argument("--rios", default="densa", choices=["densa", "hydrorivers", "dem", "no"])
    ap.add_argument("--lagos", default="hydrolakes", choices=["hydrolakes", "osm", "no"]); ap.add_argument("--min-cuenca", type=float)
    ap.add_argument("--paleta", default="milos", choices=list(PALETAS)); ap.add_argument("--escala", default="pais", choices=["pais", "provincia"])
    ap.add_argument("--azimut", type=float, default=315); ap.add_argument("--exag", type=float, default=1.0); ap.add_argument("--grosor", type=float, default=1.0)
    ap.add_argument("--fondo"); ap.add_argument("--leyenda", action="store_true"); ap.add_argument("--lado", type=int, default=4000)
    ap.add_argument("--gpu", action="store_true"); ap.add_argument("--blender"); ap.add_argument("--ancho", type=int, default=1800)
    ap.add_argument("--muestras", type=int, default=16); ap.add_argument("--factor", type=float, default=1.0); ap.add_argument("--phi", type=float, default=70)
    ap.add_argument("--luz", default="sol", choices=["sol", "hdri"])
    ap.add_argument("--red-densa"); ap.add_argument("--orden-min", type=int, default=1); ap.add_argument("--sin-perfil", action="store_true")
    ap.add_argument("--textura", default="milos", choices=list(TEXTURAS), help="textura del relieve")
    ap.add_argument("--nacientes", type=int, default=1, help="cuántos ríos principales llevan su naciente y altura (0: ninguno)")
    ap.add_argument("--nombre-rio", help="nombre del río principal para el título del perfil (vacío: automático)")
    ap.add_argument("--altura-naciente", type=float, help="metros que se rotulan en la naciente del río principal (vacío: del DEM)")
    ap.add_argument("--hueco", type=float, default=75.0, help="red densa: completa huecos de hasta estos metros (0: no)")
    ap.add_argument("--cuencas", help="archivo de cuencas (enlace de Drive o ruta); con --cuenca, el mapa es de esa cuenca completa")
    ap.add_argument("--cuenca", help="número de la cuenca (fila del archivo) o «menor» para la más pequeña con nombre de río")
    ap.add_argument("--pueblos", type=int, default=0); ap.add_argument("--picos", type=int, default=0); ap.add_argument("--montanas", type=int, default=0)
    a = ap.parse_args()
    if a.cuenca == "menor": a.cuenca = cu.mas_pequena(cu.obtener(a.cuencas), solo_rios=True)
    generar(a.provincia, a.tipo, a.dem, rios=None if a.rios == "no" else a.rios, lagos=None if a.lagos == "no" else a.lagos, min_cuenca=a.min_cuenca,
            paleta=a.paleta, escala=a.escala, azimut=a.azimut, exag=a.exag, grosor=a.grosor, fondo=a.fondo, leyenda=a.leyenda, lado=a.lado,
            ancho=a.ancho, muestras=a.muestras, gpu=a.gpu, blender=a.blender, factor=a.factor, phi=a.phi, luz=a.luz, mostrar=False,
            pueblos=a.pueblos, picos=a.picos, montanas=a.montanas, red_densa=a.red_densa, orden_min=a.orden_min, perfil=not a.sin_perfil,
            nombre_rio=a.nombre_rio, nacientes=a.nacientes, estilo=a.textura, cuenca=a.cuenca, cuencas=a.cuencas, hueco=a.hueco,
            altura_naciente=a.altura_naciente)
