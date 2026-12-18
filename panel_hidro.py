"""Panel interactivo (ipywidgets) para Colab: elegir la provincia y generar su mapa hidrológico (ríos con grosor según el caudal,
lagos y relieve sombreado) en 3D o en 2D, al estilo de los «Hydrologic map» de Milos Popovic.

    import panel_hidro as ph
    ph.mostrar()

No hace falta ninguna cuenta. Ríos: tu red densa propia (enlace de Drive o ruta; orden de Strahler), HydroSHEDS HydroRIVERS (se descarga una vez por sesión) o la red derivada del relieve que trae el repositorio.
Lagos: HydroSHEDS HydroLAKES u OpenStreetMap. Relieve: AWS Terrarium (como Milos), Copernicus GLO-30 o GEM-15. Límites: IGN (provincias.gpkg).
Blender usa siempre la GPU cuando la sesión la tiene; sin GPU, el 3D se detiene antes de instalar Blender salvo que se marque «Permitir CPU»."""
import os, sys, subprocess, time, traceback
AQUI_ = os.path.dirname(os.path.abspath(__file__))
# Que los demás módulos se lean siempre de esta copia del repositorio y no de una versión vieja que quedó en memoria
# (por ejemplo, de otra carpeta hidrologia_3D clonada antes en la misma sesión de Colab).
if sys.path[:1] != [AQUI_]: sys.path.insert(0, AQUI_)
for _m in ("relieve", "hidro", "mapa_hidro", "gem15", "capas", "capas_geo", "cuencas", "red_densa", "nombre_rio", "render_bl", "preparar_hidrosheds"):
    sys.modules.pop(_m, None)

AQUI = os.path.dirname(os.path.abspath(__file__))
DEMS = {"SRTM / AWS Terrarium (~20 m, como Milos)": "terrarium", "Copernicus GLO-30 (30 m)": "cop30", "GEM-15 de Google (15 m, más detalle)": "gem15"}
RIOS = {"Red densa propia (grosor según el orden de Strahler)": "densa", "HydroSHEDS HydroRIVERS (caudal medio, como Milos)": "hydrorivers",
        "Derivados del relieve (sin descarga)": "dem", "Sin ríos": None}
HUECOS = [("no tocar la red", 0.0), ("huecos de hasta 25 m", 25.0), ("huecos de hasta 75 m", 75.0), ("huecos de hasta 150 m", 150.0)]
ORDENES = [("todos (desde el orden 1)", 1), ("desde el orden 2", 2), ("desde el orden 3", 3), ("desde el orden 4", 4), ("desde el orden 5", 5)]
LAGOS = {"HydroSHEDS HydroLAKES (como Milos)": "hydrolakes", "OpenStreetMap (embalses y lagunas ≥ 5 ha)": "osm", "Sin lagos": None}
DENSIDAD = [("todos los tramos", None), ("cuencas ≥ 25 km²", 25), ("cuencas ≥ 50 km²", 50), ("cuencas ≥ 100 km²", 100),
            ("cuencas ≥ 250 km²", 250), ("solo ríos grandes (≥ 500 km²)", 500)]
# calidad -> (lado del mapa o de la textura en px, ancho del render 3D en px, muestras de Cycles)
CALIDAD_3D = {"borrador (1800 px, 16 muestras)": (4000, 1800, 16), "buena (3000 px, 32 muestras)": (6000, 3000, 32), "alta (3600 px, 40 muestras)": (7200, 3600, 40)}
CALIDAD_2D = {"pantalla (3000 px)": (3000, 0, 0), "buena (4000 px)": (4000, 0, 0), "impresión (6000 px)": (6000, 0, 0)}
FONDOS_PANEL = [("crema (como Milos)", "crema"), ("blanco", "blanco"), ("gris claro", "gris claro"), ("arena", "arena"),
                ("gris oscuro", "gris oscuro"), ("azul noche", "azul noche"), ("negro", "negro"), ("color propio…", "propio")]


def nombre_gpu():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], capture_output=True, text=True, timeout=10)
        return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else None
    except Exception: return None


COMO_PONER_GPU = "Entorno de ejecución → Cambiar tipo de entorno → Acelerador de hardware: GPU T4 → Guardar"
MSG_SIN_GPU = ("Esta sesión de Colab no tiene GPU y el mapa 3D usa Blender, que por CPU tarda muchísimo más. "
               f"Cambia a GPU: {COMO_PONER_GPU}, y vuelve a ejecutar desde la celda 1. "
               "Si de verdad quieres seguir por CPU, marca «Permitir CPU» en el panel y vuelve a generar. El tipo «2D rápido» no necesita GPU.")


def generar_una(provincia, tipo="3d", dem="terrarium", calidad=None, rios="densa", lagos="hydrolakes", min_cuenca=None, grosor=1.0,
                paleta="milos", escala="pais", azimut=315, exag=1.0, titulo=None, nombre=None, autor=None, fondo=None, leyenda=False,
                progreso=None, blender=None, gpu=None, carpeta="salidas_hidro", trabajo="trabajo_hidro", pueblos=0, picos=0, montanas=0,
                carpeta_datos="datos_capas", factor=1.0, phi=70, luz="sol", red_densa=None, orden_min=1, perfil=True, resaltar=True, nombre_rio=None, nacientes=1, estilo="milos",
                cuenca=None, cuencas=None, cubre=True, hueco=75.0, altura_naciente=None):
    """Genera UN mapa y devuelve [imagen PNG] (solo la imagen: sin GeoTIFF, GeoPackage ni perfil aparte). tipo: "3d" (Blender) o "2d" (rápido).
    gpu=None: Blender usa la GPU si la sesión la tiene."""
    import mapa_hidro as mh
    if gpu is None: gpu = bool(nombre_gpu())
    lado, ancho, muestras = (CALIDAD_3D.get(calidad, (4000, 1800, 16)) if tipo == "3d" else CALIDAD_2D.get(calidad, (4000, 0, 0)))
    return mh.generar(provincia, tipo, dem, rios=rios, lagos=lagos, min_cuenca=min_cuenca, paleta=paleta, escala=escala, azimut=azimut,
                      exag=exag, grosor=grosor, titulo=titulo, nombre=nombre, autor=autor, fondo=fondo, leyenda=leyenda, lado=lado,
                      ancho=ancho or 1800, muestras=muestras or 16, gpu=gpu, blender=blender, factor=factor, phi=phi, luz=luz,
                      carpeta=carpeta, trabajo=trabajo, progreso=progreso, mostrar=False, pueblos=pueblos, picos=picos, montanas=montanas,
                      carpeta_datos=carpeta_datos, red_densa=red_densa, orden_min=orden_min, perfil=perfil, resaltar=resaltar,
                      nombre_rio=nombre_rio, nacientes=nacientes, estilo=estilo, cuenca=cuenca, cuencas=cuencas, cubre=cubre, hueco=hueco, exportar=False,
                      altura_naciente=altura_naciente)


def mostrar(carpeta="salidas_hidro", cuencas="", red_densa=""):
    """cuencas / red_densa: enlace de Drive o ruta de tu archivo de cuencas y de tu red densa. Si se dan, el panel los trae ya puestos
    y la lista de cuencas sale cargada al abrirlo, como la de provincias."""
    import ipywidgets as W
    from IPython.display import display, Image as IPImage, clear_output
    import relieve as rl, mapa_hidro as mh
    estado = dict(blender=None, gpu=nombre_gpu())
    est = {"description_width": "130px"}; ancho = lambda: W.Layout(width="460px")          # un Layout propio por control: así ocultar uno no oculta los demás
    titulo_caja = lambda t: W.HTML(f"<b style='font:13px sans-serif'>{t}</b>")
    dd_prov = W.Dropdown(options=rl.provincias(), description="Provincia", layout=ancho(), style=est)
    # zona: provincia o cuenca completa
    tb_zona = W.ToggleButtons(options=[("Provincia", "provincia"), ("Cuenca completa", "cuenca")], description="Zona",
                              style={"description_width": "130px", "button_width": "150px"})
    t_cue = W.Text(value=str(cuencas or "").strip(), description="Cuencas", placeholder=("vacío = las cuencas que trae el repositorio; o enlace de Drive / ruta de otro archivo" if os.path.exists(os.path.join(AQUI, "datos", "cuencas.gpkg")) else "enlace de Drive del .gpkg de cuencas o ruta /content/drive/MyDrive/…"),
                   layout=ancho(), style=est, continuous_update=False)
    b_cue = W.Button(description="Cargar cuencas", icon="refresh", layout=W.Layout(width="160px"))
    SIN_CUE = [("— pega arriba el enlace de tus cuencas y se carga la lista —", None)]
    dd_cue = W.Dropdown(options=SIN_CUE, value=None, description="Cuenca", layout=ancho(), style=est)
    cb_solo = W.Checkbox(value=True, description="Solo cuencas con nombre de río", indent=False)
    cb_cubre = W.Checkbox(value=True, description="Área y provincias que cubre (en pequeño bajo el título)", indent=False)
    lbl_cue = W.HTML("<span style='font:11px sans-serif;color:#777'>Pega el enlace de Drive de tu archivo de cuencas (compartido como «Cualquier "
                     "persona con el enlace») o su ruta: la lista se carga sola y se despliega como la de provincias (el botón la vuelve a cargar). La lista va de la más pequeña a la más grande. El mapa, el "
                     "río principal y su perfil se hacen con la cuenca completa, aunque pase por varias provincias.</span>")
    caja_cue = W.VBox([W.HBox([t_cue, b_cue]), W.HBox([dd_cue, cb_solo]), cb_cubre, lbl_cue])
    estado_cue = dict(ruta=None)
    import cuencas as _cu; cu_repo = getattr(_cu, "REPO", os.path.join(AQUI_, "datos", "cuencas.gpkg"))

    def cargar_cuencas(_=None):
        import cuencas as cu
        with out:
            try:
                estado_cue["ruta"] = cu.obtener(t_cue.value.strip(), "trabajo_hidro")
                ops = cu.lista(estado_cue["ruta"], solo_rios=cb_solo.value)
                dd_cue.options = ops or SIN_CUE; dd_cue.value = dd_cue.options[0][1]          # la más pequeña
                dd_cue.description = f"Cuenca ({len(ops)})"
                print(f"{len(ops)} cuencas cargadas; la primera es la más pequeña.")
            except BaseException as e:
                if isinstance(e, KeyboardInterrupt): raise
                estado_cue["ruta"] = None; dd_cue.options = SIN_CUE; dd_cue.description = "Cuenca"
                print("No se pudieron leer las cuencas:", str(e)[:400])
    b_cue.on_click(cargar_cuencas)
    t_cue.observe(lambda c: cargar_cuencas() if c["new"].strip() or os.path.exists(cu_repo) else None, names="value")     # al pegar el enlace (Enter o clic fuera)
    cb_solo.observe(lambda _: cargar_cuencas() if estado_cue["ruta"] else None, names="value")

    def cambia_zona(_):
        es_cue = tb_zona.value == "cuenca"
        caja_cue.layout.display = "" if es_cue else "none"; dd_prov.layout.display = "none" if es_cue else ""
        if es_cue and not estado_cue["ruta"] and (t_cue.value.strip() or os.path.exists(cu_repo)): cargar_cuencas()
    tb_zona.observe(cambia_zona, names="value")
    tb_tipo = W.ToggleButtons(options=[("3D (Blender)", "3d"), ("2D rápido", "2d")], description="Tipo", style={"description_width": "130px", "button_width": "150px"})
    dd_dem = W.Dropdown(options=list(DEMS.items()), value="terrarium", description="Relieve (DEM)", layout=ancho(), style=est)
    dd_cal = W.Dropdown(options=list(CALIDAD_3D), description="Calidad", layout=ancho(), style=est)
    # agua
    dd_rios = W.Dropdown(options=list(RIOS.items()), value="densa", description="Ríos", layout=ancho(), style=est)
    import red_densa as _rd
    t_red = W.Text(value=str(red_densa or "").strip() or getattr(_rd, "FIJA", ""), description="Red densa", placeholder="enlace de Drive del .gpkg o ruta /content/drive/MyDrive/…", layout=ancho(), style=est)
    b_drive = W.Button(description="Montar mi Drive", icon="hdd-o", layout=W.Layout(width="160px"))
    lbl_red = W.HTML("<span style='font:11px sans-serif;color:#777'>Pega el enlace de Drive de tu red densa (compartida como «Cualquier persona con el "
                     "enlace»; se baja una vez por sesión) o monta tu Drive y pega la ruta del archivo. El orden de Strahler se calcula una vez para "
                     "toda la red.</span>")
    dd_orden = W.Dropdown(options=ORDENES, value=1, description="Orden mínimo", layout=ancho(), style=est)
    dd_hueco = W.Dropdown(options=HUECOS, value=75.0, description="Tramos rotos", layout=ancho(), style=est)
    lbl_hueco = W.HTML("<span style='font:11px sans-serif;color:#777'>Une con un tramo recto cada río cortado con el río al que llega, si el "
                       "hueco no pasa de esa distancia y el tramo apunta hacia él (las nacientes no se tocan).</span>")
    caja_red = W.VBox([W.HBox([t_red, b_drive]), lbl_red, dd_orden, dd_hueco, lbl_hueco])
    dd_dens = W.Dropdown(options=DENSIDAD, value=None, description="Densidad", layout=ancho(), style=est)

    def montar(_):
        try:
            from google.colab import drive
            drive.mount("/content/drive"); t_red.placeholder = "ruta: /content/drive/MyDrive/…/Red densa_rios.gpkg"
        except ImportError: print("Montar Drive solo funciona dentro de Colab.")
    b_drive.on_click(montar)

    def cambia_rios(_):
        es_densa = dd_rios.value == "densa"
        caja_red.layout.display = "" if es_densa else "none"; dd_dens.layout.display = "none" if es_densa else ""
    dd_rios.observe(cambia_rios, names="value"); cambia_rios(None)
    sl_gro = W.FloatSlider(value=1.0, min=0.25, max=3.0, step=0.25, description="Grosor de ríos", readout_format=".2f", layout=ancho(), style=est)
    dd_lagos = W.Dropdown(options=list(LAGOS.items()), value="hydrolakes", description="Lagos", layout=ancho(), style=est)
    cb_ley = W.Checkbox(value=True, description="Leyenda de grosores (orden de Strahler o caudal)", indent=False)
    cb_perfil = W.Checkbox(value=True, description="Perfil longitudinal del río principal", indent=False)
    cb_resaltar = W.Checkbox(value=True, description="Resaltar el río principal en el mapa", indent=False)
    t_rio = W.Text(value="", description="Río principal", placeholder="vacío = nombre automático (OSM / GeoNames); p. ej. Río Ocoa",
                   layout=ancho(), style=est)
    dd_prov.observe(lambda _: setattr(t_rio, "value", ""), names="value")
    dd_cue.observe(lambda _: setattr(t_rio, "value", ""), names="value")
    cb_nac = W.Checkbox(value=True, description="Naciente del río principal y su altura", indent=False)      # el nombre escrito es de una sola provincia
    t_nac = W.Text(value="", description="Altura naciente", placeholder="vacío = del DEM (el Ozama va fijo en 462.98 m); p. ej. 462.98",
                   layout=ancho(), style=est)
    dd_prov.observe(lambda _: setattr(t_nac, "value", ""), names="value")
    dd_cue.observe(lambda _: setattr(t_nac, "value", ""), names="value")
    lbl_agua = W.HTML("<span style='font:11px sans-serif;color:#777'>Con la red densa, el grosor sigue el orden de Strahler; con HydroRIVERS, el caudal "
                      "medio; con la red del relieve, un caudal estimado por su cuenca. HydroSHEDS (≈1 GB) se descarga una sola vez por sesión. El río "
                      "principal es el de recorrido más largo dentro de la provincia (o de la cuenca); su perfil sale bajo el mapa y aparte en PNG y CSV.</span>")
    caja_agua = W.VBox([titulo_caja("Agua"), dd_rios, caja_red, dd_dens, sl_gro, dd_lagos, W.HBox([cb_perfil, cb_resaltar]), t_rio, cb_nac, t_nac, cb_ley, lbl_agua])
    # relieve
    dd_tex = W.Dropdown(options=[(v, k) for k, v in mh.TEXTURAS.items()], value="milos", description="Textura", layout=ancho(), style=est)
    dd_pal = W.Dropdown(options=[(v, k) for k, v in mh.NOMBRES_PALETA.items()], value="milos", description="Paleta", layout=ancho(), style=est)
    dd_tex.observe(lambda _: setattr(dd_pal.layout, "display", "" if dd_tex.value in ("milos", "detalle") else "none"), names="value")
    dd_esc = W.Dropdown(options=[("Del país (misma altura, mismo color)", "pais"), ("De la provincia o cuenca (más contraste)", "provincia")],
                        value="pais", description="Escala de color", layout=ancho(), style=est)
    sl_exag = W.FloatSlider(value=1.0, min=0.25, max=3.0, step=0.25, description="Sombreado", readout_format=".2f", layout=ancho(), style=est)
    sl_az = W.IntSlider(value=315, min=0, max=355, step=5, description="Luz desde (°)", layout=ancho(), style=est)
    lbl_az = W.HTML("<span style='font:11px sans-serif;color:#777'>315 = noroeste (0 norte, 90 este, 180 sur, 270 oeste)</span>")
    caja_rel = W.VBox([titulo_caja("Relieve"), dd_tex, dd_pal, dd_esc, sl_exag, sl_az, lbl_az])
    # solo 3D
    sl_fac = W.FloatSlider(value=1.0, min=0.25, max=3.0, step=0.25, description="Exageración", readout_format=".2f", layout=ancho(), style=est)
    sl_phi = W.IntSlider(value=70, min=30, max=90, step=5, description="Cámara (°)", layout=ancho(), style=est)
    dd_luz = W.Dropdown(options=[("Sol desde el mismo lado que el sombreado", "sol"), ("HDRI «Photo Studio Loft Hall» de Poly Haven (como Milos)", "hdri")],
                        value="sol", description="Luz del 3D", layout=ancho(), style=est)
    caja_3d = W.VBox([titulo_caja("3D"), sl_fac, sl_phi, dd_luz])
    # textos y fondo
    dd_fondo = W.Dropdown(options=FONDOS_PANEL, value="crema", description="Fondo", layout=ancho(), style=est)
    cp_fondo = W.ColorPicker(value="#faf9f3", description="Color propio", concise=False, layout=W.Layout(width="300px", display="none"), style=est)
    dd_fondo.observe(lambda _: setattr(cp_fondo.layout, "display", "" if dd_fondo.value == "propio" else "none"), names="value")
    t_tit = W.Text(value="", description="Título", placeholder="vacío = sin título, solo el nombre", layout=ancho(), style=est)
    t_nom = W.Text(value="", description="Nombre", placeholder="vacío = la provincia o la cuenca en mayúsculas", layout=ancho(), style=est)
    t_aut = W.Text(value="", description="Elaboración", placeholder=f"vacío = {rl.AUTOR}", layout=ancho(), style=est)
    # capas
    cb_pueblos = W.Checkbox(value=False, description="Pueblos", indent=False); cb_picos = W.Checkbox(value=False, description="Picos", indent=False)
    cb_mont = W.Checkbox(value=False, description="Montañas", indent=False)
    cb_rios = W.Checkbox(value=True, description="Ríos", indent=False)
    n_pue = W.BoundedIntText(value=6, min=1, max=20, description="cuántos", layout=W.Layout(width="150px"), style={"description_width": "60px"})
    n_pic = W.BoundedIntText(value=4, min=1, max=15, description="cuántos", layout=W.Layout(width="150px"), style={"description_width": "60px"})
    capas_lbl = W.HTML("<span style='font:12px sans-serif;color:#555'>Capas sobre el mapa, en 2D y en 3D (pueblos, picos y montañas de GeoNames; "
                       "se descargan una vez por provincia y se añaden a los créditos). «Ríos» enciende o apaga la red de ríos:</span>")
    capas_caja = W.VBox([capas_lbl, W.HBox([cb_pueblos, n_pue, cb_picos, n_pic]), W.HBox([cb_mont, cb_rios])])
    cb_rios.observe(lambda _: setattr(dd_rios, "disabled", not cb_rios.value), names="value")
    cb_cpu = W.Checkbox(value=False, description="Permitir CPU (mucho más lento)", indent=False)
    cb_desc = W.Checkbox(value=True, description="Descargar al terminar", indent=False)
    html_gpu = W.HTML(f"<span style='font:12px sans-serif;color:#2a7'><b>GPU detectada: {estado['gpu']}</b>. Blender la usará.</span>" if estado["gpu"] else
                      "<span style='font:12px sans-serif;color:#b00'><b>Sin GPU en esta sesión.</b> El 3D se detendrá antes de empezar. "
                      f"Para usar la GPU: {COMO_PONER_GPU}, y vuelve a ejecutar desde la celda 1. Para seguir por CPU a propósito, marca «Permitir CPU».</span>")
    b_gen = W.Button(description="Generar mapa", button_style="primary", icon="map", layout=W.Layout(width="200px"))
    barra = W.FloatProgress(value=0, min=0, max=1, description="Progreso", bar_style="info", layout=W.Layout(width="540px"), style=est)
    etq = W.HTML("<span style='font:12px sans-serif;color:#555'>En espera</span>")
    out = W.Output()
    hist = W.Dropdown(options=[], description="Ya generados", layout=W.Layout(width="540px"), style=est)
    b_redesc = W.Button(description="Descargar", icon="download", layout=W.Layout(width="130px"))

    def prog(f, t=""):
        barra.value = max(0.0, min(1.0, f)); etq.value = f"<span style='font:12px sans-serif;color:#333'><b>{int(barra.value * 100)} %</b> · {t}</span>"

    def cambia_tipo(_):
        es3d = tb_tipo.value == "3d"
        dd_cal.options = list(CALIDAD_3D if es3d else CALIDAD_2D)
        dd_cal.value = "borrador (1800 px, 16 muestras)" if es3d else "buena (4000 px)"
        html_gpu.layout.display = "" if es3d else "none"
        caja_3d.layout.display = "" if es3d else "none"
        cb_cpu.layout.display = "" if es3d and not estado["gpu"] else "none"
    tb_tipo.observe(cambia_tipo, names="value"); cambia_tipo(None)

    def descargar(arch):
        try:
            from google.colab import files
            for a in arch:
                if os.path.exists(a): files.download(a)
        except ImportError: print("(fuera de Colab: los archivos quedan en", os.path.abspath(carpeta), ")")

    def refrescar_hist():
        hist.options = sorted(f for f in os.listdir(carpeta) if f.endswith(".png") and not f.startswith("_")) if os.path.isdir(carpeta) else []

    def generar(_):
        b_gen.disabled = True; barra.bar_style = "info"; prog(0.0, "Iniciando…")
        with out:
            clear_output(); prov, tipo, t0 = dd_prov.value, tb_tipo.value, time.time()
            es_cue = tb_zona.value == "cuenca"
            if es_cue and dd_cue.value is None:
                barra.bar_style = "warning"; etq.value = "<span style='font:12px sans-serif;color:#b00'><b>Falta la cuenca.</b> Pega el enlace y pulsa «Cargar cuencas».</span>"
                print("Pega el enlace de tu archivo de cuencas, pulsa «Cargar cuencas» y elige una."); b_gen.disabled = False; return
            if cb_rios.value and dd_rios.value == "densa" and not t_red.value.strip():
                barra.bar_style = "warning"; etq.value = ("<span style='font:12px sans-serif;color:#b00'><b>Falta tu red densa.</b> Pega su enlace de Drive o su ruta, "
                                                          "o elige HydroSHEDS en «Ríos».</span>")
                print("Pega el enlace de Drive de tu red densa (o su ruta) en «Red densa», o elige HydroSHEDS en «Ríos»."); b_gen.disabled = False; return
            alt_nac = None
            if t_nac.value.strip():                                             # «462.98» o «462,98»
                try: alt_nac = float(t_nac.value.strip().lower().replace("m", "").replace("t", "").replace(" ", "").replace(",", "."))
                except ValueError:
                    barra.bar_style = "warning"; etq.value = "<span style='font:12px sans-serif;color:#b00'><b>Altura naciente no válida.</b> Escribe solo el número, p. ej. 462.98.</span>"
                    print("Escribe la altura de la naciente como número, p. ej. 462.98, o déjala vacía para usar la del DEM."); b_gen.disabled = False; return
            if tipo == "3d" and not estado["gpu"] and not cb_cpu.value:          # se detiene antes de instalar Blender
                barra.bar_style = "warning"; barra.value = 0
                etq.value = "<span style='font:12px sans-serif;color:#b00'><b>Detenido: no hay GPU.</b> Cambia a GPU T4, marca «Permitir CPU» o usa «2D rápido».</span>"
                print(MSG_SIN_GPU); b_gen.disabled = False; return
            try:
                if tipo == "3d" and estado.get("blender") is None:
                    prog(0.01, "Instalando Blender (una sola vez por sesión, ≈1 min)…")
                    print("Instalando Blender (una sola vez por sesión, ≈1 min)…"); estado["blender"] = mh.instalar_blender()
                print(f"Generando mapa hidrológico {'3D' if tipo == '3d' else '2D'} de {dd_cue.label if es_cue else dd_prov.label}…")
                fondo = cp_fondo.value if dd_fondo.value == "propio" else dd_fondo.value
                arch = generar_una(prov, tipo, dd_dem.value, dd_cal.value, rios=(dd_rios.value if cb_rios.value else None), lagos=dd_lagos.value,
                                   min_cuenca=dd_dens.value, grosor=sl_gro.value, paleta=dd_pal.value, escala=dd_esc.value, azimut=sl_az.value,
                                   exag=sl_exag.value, titulo=t_tit.value.strip() or None, nombre=t_nom.value.strip() or None,
                                   autor=t_aut.value.strip() or None, fondo=fondo, leyenda=cb_ley.value, progreso=prog,
                                   blender=estado["blender"], gpu=bool(estado["gpu"]), carpeta=carpeta,
                                   pueblos=(n_pue.value if cb_pueblos.value else 0), picos=(n_pic.value if cb_picos.value else 0),
                                   montanas=(3 if cb_mont.value else 0), factor=sl_fac.value, phi=sl_phi.value, luz=dd_luz.value,
                                   red_densa=t_red.value.strip() or None, orden_min=dd_orden.value, perfil=cb_perfil.value, resaltar=cb_resaltar.value,
                                   nombre_rio=t_rio.value.strip() or None, nacientes=(1 if cb_nac.value else 0), estilo=dd_tex.value,
                                   cuenca=(dd_cue.value if es_cue else None), cuencas=((t_cue.value.strip() or None) if es_cue else None), cubre=cb_cubre.value, hueco=dd_hueco.value,
                                   altura_naciente=alt_nac)
                from PIL import Image
                Image.MAX_IMAGE_PIXELS = None
                im = Image.open(arch[0]); im.thumbnail((1300, 1300)); vp = os.path.join(carpeta, "_vista.jpg"); im.convert("RGB").save(vp, quality=90); display(IPImage(vp))
                print(f"Listo en {(time.time() - t0) / 60:.1f} min: {', '.join(os.path.basename(a) for a in arch)}")
                refrescar_hist(); barra.bar_style = "success"; prog(1.0, f"Listo en {(time.time() - t0) / 60:.1f} min")
                if cb_desc.value: descargar(arch[:1])                                  # solo la imagen PNG
            except BaseException as e:
                if isinstance(e, KeyboardInterrupt): raise
                barra.bar_style = "danger"; etq.value = "<span style='font:12px sans-serif;color:#b00'>Falló (ver detalle abajo)</span>"
                print("Falló:", str(e)[:600] if isinstance(e, SystemExit) else repr(e)[:400])
                if not isinstance(e, SystemExit): traceback.print_exc()
        b_gen.disabled = False
    b_gen.on_click(generar)

    def redescargar(_):
        with out:
            if hist.value:
                descargar([os.path.join(carpeta, hist.value)])
    b_redesc.on_click(redescargar); refrescar_hist()
    panel = W.VBox([W.HTML("<h3>Mapas hidrológicos por provincia o por cuenca</h3><div style='font:12px sans-serif;color:#555'>Elige la provincia (o una cuenca completa de tu archivo), el tipo de mapa, "
                           "los ríos y lagos y las capas que quieras, y pulsa <b>Generar mapa</b>. Cada mapa trae también el DEM recortado en GeoTIFF y "
                           "los ríos y lagos en GeoPackage (y el perfil del río principal en PNG y CSV). Puedes repetir con otra provincia las veces que quieras.</div>"),
                    tb_zona, dd_prov, caja_cue, tb_tipo, dd_dem, dd_cal, caja_agua, caja_rel, caja_3d, dd_fondo, cp_fondo, t_tit, t_nom, t_aut, capas_caja, html_gpu,
                    W.HBox([cb_cpu, cb_desc]), b_gen, barra, etq, out, W.HBox([hist, b_redesc])])
    cambia_zona(None); display(panel)
    if t_cue.value.strip() or os.path.exists(cu_repo): cargar_cuencas()      # lista de cuencas lista al abrir el panel, como la de provincias
    return dict(provincia=dd_prov, zona=tb_zona, cuencas=t_cue, cargar_cuencas=cargar_cuencas, cuenca=dd_cue, solo_rios=cb_solo, cubre=cb_cubre, tipo=tb_tipo, generar=generar, panel=panel, calidad=dd_cal, dem=dd_dem,
                agua=dict(rios=dd_rios, red_densa=t_red, orden_min=dd_orden, tramos_rotos=dd_hueco, densidad=dd_dens, grosor=sl_gro, lagos=dd_lagos, leyenda=cb_ley,
                          perfil=cb_perfil, resaltar=cb_resaltar, nombre_rio=t_rio, nacientes=cb_nac, altura_naciente=t_nac),
                relieve=dict(textura=dd_tex, paleta=dd_pal, escala=dd_esc, sombreado=sl_exag, azimut=sl_az),
                estilo=dict(exageracion=sl_fac, camara=sl_phi, luz=dd_luz, fondo=dd_fondo, color_propio=cp_fondo),
                textos=dict(titulo=t_tit, nombre=t_nom, autor=t_aut),
                capas=dict(pueblos=cb_pueblos, n_pueblos=n_pue, picos=cb_picos, n_picos=n_pic, montanas=cb_mont, rios=cb_rios))
