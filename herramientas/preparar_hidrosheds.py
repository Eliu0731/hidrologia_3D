"""Recorta HydroRIVERS y HydroLAKES (HydroSHEDS, WWF) a La Española y los guarda en datos/ como GeoPackage pequeños.

    python herramientas/preparar_hidrosheds.py            # descarga los zip oficiales, recorta y escribe datos/*.gpkg

Así el cuaderno de Colab no tiene que bajar ~1 GB en cada sesión: lee los recortes del repositorio. Lo ejecuta el flujo de
GitHub Actions «Datos HydroSHEDS» (.github/workflows/datos_hidrosheds.yml); también se puede correr a mano.
Fuentes: Lehner & Grill (2013) HydroRIVERS v1.0; Messager et al. (2016) HydroLAKES v1.0. https://www.hydrosheds.org
"""
import os, sys, zipfile, subprocess
import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
DATOS = os.path.join(AQUI, "..", "datos")
CAJA = (-74.6, 17.3, -68.1, 20.2)            # La Española con margen (lon0, lat0, lon1, lat1)
URL_RIOS = "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_na_shp.zip"
URL_LAGOS = "https://data.hydrosheds.org/file/hydrolakes/HydroLAKES_polys_v10_shp.zip"
CAMPOS_RIOS = ["HYRIV_ID", "NEXT_DOWN", "MAIN_RIV", "LENGTH_KM", "UPLAND_SKM", "DIS_AV_CMS", "ORD_STRA", "ORD_FLOW"]
CAMPOS_LAGOS = ["Hylak_id", "Lake_name", "Lake_type", "Lake_area", "Dis_avg", "Elevation"]


def bajar(url, carpeta):
    os.makedirs(carpeta, exist_ok=True); f = os.path.join(carpeta, os.path.basename(url))
    if not (os.path.exists(f) and zipfile.is_zipfile(f)):
        print("descargando", url, flush=True)
        subprocess.run(["curl", "-fL", "--retry", "5", "--retry-delay", "10", "-o", f, url], check=True)
    return f


def shp_en_zip(zf):
    n = next(n for n in zipfile.ZipFile(zf).namelist() if n.lower().endswith(".shp"))
    return f"/vsizip/{os.path.abspath(zf)}/{n}"


def recortar(zf, campos, salida, capa, caja=CAJA):
    from pyogrio import read_info
    from pyogrio.raw import read, write
    ruta = shp_en_zip(zf)
    disp = [c for c in campos if c in list(read_info(ruta)["fields"])]
    meta, _, geom, cols = read(ruta, bbox=caja, columns=disp)
    print(f"{os.path.basename(salida)}: {len(geom)} elementos", flush=True)
    if os.path.exists(salida): os.remove(salida)
    write(salida, geometry=geom, field_data=cols, fields=disp, geometry_type=meta["geometry_type"], crs="EPSG:4326",
          driver="GPKG", layer=capa, promote_to_multi=meta["geometry_type"].startswith("Polygon"))
    return salida


def preparar(carpeta_zip="trabajo_hidrosheds", datos=DATOS, borrar_zip=False):
    """Descarga los dos zip de HydroSHEDS, los recorta a La Española y devuelve las rutas de los GeoPackage."""
    os.makedirs(datos, exist_ok=True); out = []
    for url, campos, nombre, capa in ((URL_RIOS, CAMPOS_RIOS, "hydrorivers_espanola.gpkg", "rios"),
                                      (URL_LAGOS, CAMPOS_LAGOS, "hydrolakes_espanola.gpkg", "lagos")):
        zf = bajar(url, carpeta_zip)
        out.append(recortar(zf, campos, os.path.join(datos, nombre), capa))
        if borrar_zip: os.remove(zf)
    return out


if __name__ == "__main__":
    print(preparar(borrar_zip="--borrar" in sys.argv))
