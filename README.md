# Mapas hidrológicos por provincia – República Dominicana

[![Abrir en Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Eliu0731/hidrologia_3D/blob/main/hidrologia_3d_colab.ipynb)

Mapas por provincia de los **ríos, lagos y el relieve** de la República Dominicana. Cada río se dibuja con un **grosor que sigue su orden de Strahler** (con una red densa de ríos propia) o su **caudal medio** (HydroRIVERS), sobre un relieve sombreado en tintas hipsométricas (verde → ocre → marrón → gris claro), con los lagos y embalses en azul oscuro. Los límites son los oficiales del IGN. Sigue el mismo diseño de trabajo que [masterrelieve3d](https://github.com/Eliu0731/masterrelieve3d) y [3dCobertura](https://github.com/Eliu0731/3dCobertura): un cuaderno de Colab con un panel, Blender en GPU y créditos con el autor.

Es una réplica en Python de los «Hydrologic map» de Milos Popovic ([3d-river-maps](https://github.com/milos-agathon/3d-river-maps)), escritos en R con HydroSHEDS, `elevatr` y `rayshader`.

Composición, como la de Milos:
- **Título** arriba a la izquierda: el nombre de la provincia (o de la cuenca) en mayúsculas, sin la línea «Mapa hidrológico». Si quieres una línea encima, escríbela en «Título» del panel.
- **Créditos** abajo a la izquierda: autor e inspiración, y en otra línea las fuentes de datos.
- **Leyenda de grosores** (orden de Strahler o caudal).
- **Perfil longitudinal del río principal** bajo el mapa, con el río resaltado en azul claro.
- Fondo crema por defecto.

Hay dos tipos de mapa:
- **3D con Blender** (`mapa_hidro.mapa_3d`): el mapa 2D se usa como textura de una malla del relieve y se renderiza con Cycles, con cámara ortográfica inclinada (70° por defecto), exageración automática ajustable y luz de **sol** o el **HDRI «Photo Studio Loft Hall»** de Poly Haven (CC0), el mismo que usa Milos.
- **2D rápido** (`mapa_hidro.generar(..., tipo="2d")`): en segundos y sin GPU.

## Datos
- **Red densa propia** (la fuente por defecto, siempre la primera del panel): cualquier capa de líneas de ríos (GeoPackage, shapefile en zip o GeoJSON), por ejemplo la que sale de QGIS, SAGA o GRASS sobre un DEM. El panel ya trae fija la red densa de ríos de la República Dominicana (enlace de Google Drive en `red_densa.FIJA`), así que no hace falta pegar nada; para usar otra red, se pega su **enlace de Google Drive** (compartido como «Cualquier persona con el enlace»; se baja una vez por sesión con `gdown`) o, con Drive montado, su ruta. `red_densa.py`:
  - une los extremos de los tramos (tolerancia 1 m) y toma el sentido del agua del sentido de las líneas; si no es coherente, lo saca del relieve (en cada red conectada el agua sale por el extremo más bajo);
  - completa los **tramos rotos**: un tramo suelto cuyo extremo queda a pocos metros de otro río y apunta hacia él se une a ese río con un segmento recto (en el panel, «Tramos rotos»: no tocar la red, o huecos de hasta 25, 75 o 150 m; 75 m por defecto). Los extremos que miran hacia otro lado no se tocan, para no inventar uniones;
  - calcula el **orden de Strahler** sobre la red **completa**, no sobre el recorte de la provincia, para que un río que llega de otra provincia traiga su orden real; lo guarda en caché con los km aguas arriba de cada tramo;
  - al recortar la red con la provincia o la cuenca, un río que **sale un momento** de la zona (hasta 1,5 km) y vuelve a entrar se dibuja pegado al borde, para que no quede cortado en pedazos;
  - elige el **río principal** de la provincia: el recorrido más largo **dentro** de la provincia siguiendo el agua (así no gana un río que solo hace de frontera);
  - su **nombre** sale de la propia red (si trae un campo de nombre), de OpenStreetMap (el cauce con nombre que más lo acompaña) o de GeoNames (el cauce marcado más aguas abajo junto a él), y va en el título del perfil: «Perfil longitudinal del río Ocoa». Si no se encuentra, dice «del río principal»; en el panel puedes escribirlo a mano en «Río principal»;
  - la **naciente** del río principal se marca con un círculo azul y su **altura**: «Río Yuna · nace a 1 076 m» (si entra desde otra provincia dice «entra a … m»). La altura sale del DEM, salvo la del **Río Ozama**, que va fija en **462.98 m** (`mapa_hidro.NACIENTES_FIJAS`); en el panel, «Altura naciente» deja escribir otra a mano (vacío = la del DEM), y esa misma altura sale en el perfil. Desde Python, `nacientes=3` marca también las de sus grandes afluentes;
  - su **perfil longitudinal** sale del DEM del mapa: la línea fina es el DEM tal cual y la gruesa, el perfil corregido para que no suba nunca aguas abajo (quita puentes, árboles y celdas mezcladas con las laderas).
- **Ríos con HydroSHEDS** (opción del panel): [HydroSHEDS HydroRIVERS v1.0](https://www.hydrosheds.org/products/hydrorivers). El grosor sigue `DIS_AV_CMS` (caudal medio, m³/s) en escala logarítmica de 0,03 a 100 m³/s. Se descarga la primera vez (≈1 GB, una vez por sesión) y se recorta a La Española en `trabajo_hidro/`.
  - Si el servidor de HydroSHEDS no responde, el mapa usa la **red derivada del relieve** que trae el repositorio (`datos/rios_dem_espanola.gpkg`). Se calculó con `pysheds` sobre SRTM a 90 m (cuencas ≥ 2 km², sin el mar ni el fondo del lago Enriquillo), con un caudal estimado de 0,02 m³/s por km² de cuenca. Los créditos dicen cuál se usó.
- **Lagos**: [HydroSHEDS HydroLAKES v1.0](https://www.hydrosheds.org/products/hydrolakes), u OpenStreetMap (embalses y lagunas de 5 ha o más) como alternativa.
- **Relieve**: AWS Terrarium (SRTM, como Milos) por defecto; también Copernicus GLO-30 y GEM-15.
- **Texturas del relieve** (2D y 3D): tintas hipsométricas con sombra suave (como Milos), tintas con sombreado fino, estilo suizo, sombreado gris clásico, pendientes, mapa antiguo en sepia y relieve blanco (maqueta de yeso). La paleta de colores se elige en las dos primeras: Milos (verde → ocre → marrón → gris, como su mapa de Alemania), Rumania (verde agua pálido → amarillo ocre → marrón anaranjado, como su mapa de Rumania; `paleta="rumania"`), Iberia (verde amarillento → beige → marrón tostado; `paleta="iberia"`), verde, arena o gris. Las paletas valen igual para provincias y para cuencas completas.
- **Límites**: IGN (`provincias.gpkg`).
- **Cuencas completas** (`cuencas.py`): en vez de una provincia, el mapa puede ser de una **cuenca hidrográfica completa**. El repositorio trae las 60 cuencas de la República Dominicana (`datos/cuencas.gpkg`), así que la lista sale desplegada con sus nombres al abrir el panel, como la de provincias; también puedes usar otro archivo de cuencas (GeoPackage, shapefile o GeoJSON, en cualquier sistema de coordenadas; enlace de Drive o ruta). El río principal, su naciente y su perfil se calculan dentro de la cuenca aunque pase por varias provincias, y el título dice «Cuenca del río …», con líneas pequeñas debajo con el **área de la cuenca** y qué provincia o provincias cubre y qué parte de la cuenca cae en cada una (por ejemplo «Provincias: Espaillat (43 %) · Puerto Plata (32 %) · …»). Si la cuenca se llama como un río, ese es el nombre del río principal. El río principal es el recorrido más largo, salvo los ríos con naciente conocida (`red_densa.NACIENTES_CONOCIDAS`): el **Yuna** se sigue desde su naciente en el cerro Montoso (Bonao), para no confundirlo con el Camú, que es más largo. Donde la red se corta en un embalse (como Hatillo), el río principal sigue aguas abajo por el camino más bajo del DEM, sin saltar en línea recta. La lista va de la más pequeña a la más grande; «Solo cuencas con nombre de río» deja fuera islas, lagunas y cuencas costeras.
- **Capas opcionales**: pueblos, picos y montañas de GeoNames (`capas_geo.py`, el mismo módulo de zonasdevida). Se descargan una vez por provincia en `datos_capas/`. Si una capa no se puede descargar, el mapa sale sin ella. De GeoNames salen solo los nombres y las posiciones: **todas las alturas del mapa salen del DEM**. La de cada pico es lo más alto del DEM **AWS Terrarium** a menos de 1 km del punto de GeoNames (la cumbre; GeoNames suele poner el punto en la ladera, a cientos de metros de la cima), el triángulo se dibuja en esa cumbre, aunque el relieve se haga con otro DEM (`mapa_hidro.PICOS_DEM`), y con ella se eligen los picos más altos; el perfil longitudinal también se lee del DEM, y la naciente también, salvo la del Ozama (462.98 m) o la que escribas en «Altura naciente». Los picos que GeoNames llama distinto se corrigen en `capas_geo.PICOS_CORREGIDOS` (por ejemplo, «Monte Siete Picos» sale como «Loma Siete Picos»).

El **panel descarga solo la imagen del mapa en PNG** (`hidro_<nombre>_2d.png` o `_3d.png`), sin ningún otro archivo; el perfil va dentro de la imagen.

Desde Python (`mh.generar`, con `exportar=True`, el valor por defecto) se escriben además junto al mapa:
- el **DEM recortado** en **GeoTIFF** (`_dem.tif`, EPSG:32619);
- los **ríos y lagos** del mapa en **GeoPackage** (`_agua.gpkg`: capa `rios` con `strahler` y `longitud_km` en la red densa, o `caudal_m3s` y `cuenca_km2`; capa `lagos` con `area_km2`; capa `rio_principal`; capa `nacientes` con `nombre`, `altura_m`, `nace_aqui` y `km_dentro`);
- el **perfil longitudinal** del río principal como imagen (`_perfil.png`) y tabla (`_perfil.csv`: distancia, altura del DEM y altura corregida).

## Uso
**Colab:** abre `hidrologia_3d_colab.ipynb` con el botón de arriba y ejecuta las celdas **1 a 3** en orden:
1. Instalar.
2. Cargar el paquete (clona este repositorio).
3. **Panel para generar mapas** (`panel_hidro.mostrar()`), con su barra de progreso.

En el panel se elige:
- la **zona**: una provincia (las 32) o una **cuenca completa** de tu archivo de cuencas (la lista de las 60 cuencas que trae el repositorio sale desplegada al abrir el panel; para otro archivo, pega su enlace), el tipo (3D o 2D), el relieve y la calidad;
- el **agua**: fuente de los ríos (primero tu red densa con su enlace o ruta, el orden mínimo a dibujar y cuánto completar los tramos rotos; como opción, HydroSHEDS HydroRIVERS o la red del relieve con su densidad), grosor, lagos, perfil del río principal, resaltarlo, su nombre (vacío = automático) y la leyenda;
- el **relieve**: paleta, escala de color (del país o de la provincia), sombreado y dirección de la luz;
- en el 3D: exageración, inclinación de la cámara y luz (sol o HDRI);
- el **fondo**, título, nombre, elaboración y las **capas**: pueblos, picos, montañas y ríos.

No hace falta ninguna cuenta.

El 3D usa **siempre la GPU** cuando la sesión la tiene, y por eso el cuaderno se abre con **GPU T4**. Blender prueba OptiX y luego CUDA. Si la sesión no tiene GPU, el 3D se detiene antes de instalar Blender y explica cómo cambiar a T4 (Entorno de ejecución → Cambiar tipo de entorno → GPU T4). Para seguir por CPU a propósito, marca «Permitir CPU». El 2D no necesita GPU.

**Python:**
```python
import mapa_hidro as mh
red = "https://drive.google.com/file/d/…/view"                    # tu red densa (siempre la fuente por defecto)
mh.generar("Peravia", tipo="2d", red_densa=red, leyenda=True)     # devuelve [imagen .png, _dem.tif, _agua.gpkg, _perfil.png, _perfil.csv]
mh.generar("Peravia", red_densa=red, orden_min=2, leyenda=True, pueblos=6, picos=4)
import cuencas as cu
ruta = cu.obtener("https://drive.google.com/file/d/…/view")      # archivo de cuencas
cu.lista(ruta, solo_rios=True)[:3]                                 # [("Cuenca del río Dulce · 154 km²", "21"), …] de menor a mayor
mh.generar(None, tipo="2d", cuenca=cu.mas_pequena(ruta, solo_rios=True), cuencas=ruta, red_densa=red, escala="provincia")
mh.generar("Peravia", tipo="3d", blender=mh.instalar_blender(), gpu=True, ancho=3000, muestras=32,
           rios="hydrorivers", lagos="hydrolakes", min_cuenca=25,   # opción: HydroSHEDS en vez de la red densa
           grosor=1.0, paleta="milos", pueblos=6, picos=4)
```

Línea de comandos: `python mapa_hidro.py "San José de Ocoa" --tipo 2d --red-densa red.gpkg --leyenda` (con HydroSHEDS: `--rios hydrorivers`), o para la cuenca más pequeña con nombre de río: `python mapa_hidro.py --cuencas cuencas.gpkg --cuenca menor --red-densa red.gpkg --escala provincia`.

Para volver a calcular la red derivada del relieve: `pip install pysheds` y `python hidro.py`.

## Créditos
@elisaurysuárez | Inspirado en Milos Popovic.
Datos: HydroSHEDS (Lehner y Grill, 2013; Messager et al., 2016), AWS Terrain Tiles (SRTM), IGN, GeoNames, OpenStreetMap. HDRI: Poly Haven (CC0).
