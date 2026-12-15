"""Capas opcionales sobre los mapas de relieve (2D y 3D): pueblos, picos, montañas, ríos y huella construida.
Los datos vienen de capas_geo.py (GeoNames, OpenStreetMap, Overture Maps; se descargan una vez y se cachean); aquí solo se dibujan sobre la imagen PIL.
Nunca interrumpen el mapa: si una capa falla (sin red, sin datos), el mapa sale sin ella. Mismo módulo que 3dCobertura y zonasdevida, con dos añadidos
para el 3D inclinado: `que` separa lo que se pega sobre el terreno ("fondo": ríos y huella construida, van en la textura del relieve) de los
rótulos ("rotulos": pueblos, picos y montañas, van encima del render), y `proyectar(x, y)` lleva un punto UTM a su píxel en el render."""
import numpy as np
from PIL import Image, ImageDraw

import capas_geo as cg

TINTA = (28, 28, 28)
RIO = (30, 120, 200)


def hay_capas(pueblos=0, picos=0, montanas=0, rios=False, construida=False):
    return bool(pueblos or picos or montanas or rios or construida)


def fuentes_capas(pueblos=0, picos=0, montanas=0, rios=False, construida=False):
    """Textos de crédito de las capas activas."""
    t = []
    if pueblos or picos or montanas: t.append("poblados y cimas: GeoNames")
    if rios: t.append("ríos: OpenStreetMap")
    if construida: t.append("edificios: Overture Maps/OpenStreetMap")
    return t


def _texto_halo(dr, xy, t, fo, fill, halo, anchor="lm"):
    dr.text(xy, t, font=fo, fill=fill, anchor=anchor, stroke_width=max(2, int(fo.size * 0.12)), stroke_fill=halo)


def dibujar(img, geom, X0, Y1, m_px, u, fnt, carpeta_datos="datos_capas", slug="prov", pueblos=0, picos=0, montanas=0, rios=False, construida=False, caja=None,
            que="todo", proyectar=None, altura=None, ocupado=None):
    """Dibuja las capas sobre `img` (PIL, RGB o RGBA; se conserva la transparencia) y devuelve la imagen RGBA.
    geom: límite de la provincia (EPSG:32619); (X0, Y1): coordenadas UTM de la esquina superior izquierda de `img`; m_px: metros por píxel de `img`;
    u: escala de tipografías (1 = mapa de ~4000 px); fnt(negrita, px) -> fuente PIL; caja = (x0, y0, x1, y1) zona donde se permiten rótulos.
    que: "todo", "fondo" (solo ríos y huella construida) o "rotulos" (solo pueblos, picos y montañas).
    proyectar(x, y) -> (px, py): posición de un punto UTM en `img` (para el render 3D inclinado); si no se da, se usa X0, Y1 y m_px.
    altura(x, y) -> metros o None: altitud del DEM del mapa para rotular los picos (sin ella, los picos van solo con su nombre).
    ocupado: lista de cajas (x0, y0, x1, y1) ya ocupadas en `img` por otros rótulos (p. ej. las nacientes); se respeta y se amplía."""
    if not hay_capas(pueblos, picos, montanas, rios, construida): return img
    if que == "fondo": pueblos = picos = montanas = 0
    if que == "rotulos": rios = construida = False
    if not hay_capas(pueblos, picos, montanas, rios, construida): return img.convert("RGBA")
    ox = oy = 0
    P = proyectar or (lambda x, y: (ox + (x - X0) / m_px, oy + (Y1 - y) / m_px))
    capa = Image.new("RGBA", img.size, (0, 0, 0, 0)); dr = ImageDraw.Draw(capa)
    cx0, cy0, cx1, cy1 = caja or (0, 0, img.width, img.height)

    if construida:                                                                  # mancha de edificios (gris oscuro translúcido)
        try:
            m = cg.construida(geom, carpeta_datos, slug, ancho=int(min(4200, max(1500, (geom.bounds[2] - geom.bounds[0]) / 10))))
            if m is not None:
                mk, mx0, my1, mcs = m
                w = max(1, int(round(mk.shape[1] * mcs / m_px))); h = max(1, int(round(mk.shape[0] * mcs / m_px)))
                al = Image.fromarray((mk * 150).astype(np.uint8)).resize((w, h), Image.BILINEAR)
                px, py = P(mx0, my1); capa.paste(Image.new("RGBA", (w, h), (20, 20, 20, 255)), (int(round(px)), int(round(py))), al)
        except Exception as e:
            print("  (huella construida: no se pudo dibujar:", repr(e)[:90], ")")
    if rios:
        try:
            for ln in cg.rios(geom, carpeta_datos, slug):
                pts = [P(x, y) for x, y in ln]
                dr.line(pts, fill=(255, 255, 255, 190), width=max(3, int(11 * u)), joint="curve")      # halo claro para que se vea sobre el relieve
                dr.line(pts, fill=RIO + (255,), width=max(2, int(6 * u)), joint="curve")
        except Exception as e:
            print("  (ríos: no se pudieron dibujar:", repr(e)[:90], ")")

    ocupado = ocupado if ocupado is not None else []                                # cajas de rótulos y marcas ya puestos, para que no se pisen

    def libre(b): return all(b[2] < o[0] or b[0] > o[2] or b[3] < o[1] or b[1] > o[3] for o in ocupado)

    def rotulo(x, y, t, fo, fill, lado="der", marca=None, dist=0, r_marca=0):
        """Pone el rótulo a la derecha, izquierda, arriba o abajo de la marca, donde no pise otro rótulo ni otra marca; si no cabe
        en ningún lado, no se pone (ni su marca). La caja de la marca (radio r_marca) también queda ocupada."""
        px, py = P(x, y)
        if not (cx0 < px < cx1 and cy0 < py < cy1): return False
        bm = (px - r_marca, py - r_marca, px + r_marca, py + r_marca)
        if r_marca and not libre(bm): return False
        lados = [lado] + [l for l in ("der", "izq", "arr", "aba") if l != lado]
        for lad in lados:
            xy, ancla = {"der": ((px + dist, py), "lm"), "izq": ((px - dist, py), "rm"),
                         "arr": ((px, py - dist), "md"), "aba": ((px, py + dist), "ma")}[lad]
            b = dr.textbbox(xy, t, font=fo, anchor=ancla, stroke_width=max(2, int(fo.size * 0.12)))
            b = (b[0] - 4 * u, b[1] - 4 * u, b[2] + 4 * u, b[3] + 4 * u)
            if libre(b) and b[0] > cx0 and b[2] < cx1 and b[1] > cy0 and b[3] < cy1:
                ocupado.append(b)
                if r_marca: ocupado.append(bm)
                _texto_halo(dr, xy, t, fo, fill, (255, 255, 255, 235), ancla); return True
        return False

    def punto_pueblo(px, py):
        r = 13 * u; dr.ellipse([px - r, py - r, px + r, py + r], fill=TINTA + (255,), outline=(255, 255, 255, 255), width=max(2, int(3 * u)))

    def triangulo(px, py):
        r = 19 * u; dr.polygon([(px, py - r), (px - r, py + r * 0.8), (px + r, py + r * 0.8)], fill=TINTA + (255,), outline=(255, 255, 255, 255), width=max(2, int(3 * u)))

    # picos primero: su rótulo (con la altura del DEM) tiene prioridad sobre pueblos y montañas
    if picos:
        try:
            fo = fnt(False, 54 * u)
            for nom, alt, x, y in cg.cimas(geom, carpeta_datos, picos, altura):
                px, py = P(x, y)
                if rotulo(x, y, f"{nom} · {alt:,.0f} m".replace(",", " ") if alt else nom, fo, TINTA + (255,), dist=30 * u, r_marca=21 * u): triangulo(px, py)
        except Exception as e:
            print("  (picos: no se pudieron dibujar:", repr(e)[:90], ")")
    if montanas:                                                                    # cordilleras/sierras: nombre en versalitas espaciadas, sin marca
        try:
            fo = fnt(False, 56 * u)
            for nom, x, y in cg.montanas(geom, carpeta_datos, montanas):
                px, py = P(x, y); t = " ".join(nom.upper())
                b = dr.textbbox((px, py), t, font=fo, anchor="mm", stroke_width=max(2, int(fo.size * 0.12)))
                if libre(b): ocupado.append(b); _texto_halo(dr, (px, py), t, fo, (70, 70, 70, 255), (255, 255, 255, 220), "mm")
        except Exception as e:
            print("  (montañas: no se pudieron dibujar:", repr(e)[:90], ")")
    if pueblos:
        try:
            fo = fnt(True, 62 * u)
            for nom, pob, x, y in cg.pueblos(geom, carpeta_datos, pueblos):
                px, py = P(x, y)
                if rotulo(x, y, nom.upper(), fo, TINTA + (255,), dist=24 * u, r_marca=15 * u): punto_pueblo(px, py)
        except Exception as e:
            print("  (pueblos: no se pudieron dibujar:", repr(e)[:90], ")")
    return Image.alpha_composite(img.convert("RGBA"), capa)
