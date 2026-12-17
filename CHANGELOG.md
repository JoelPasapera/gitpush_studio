# Historial de cambios

Lo que cambia en cada versión de GitPush Studio, de la más reciente a la más antigua. Lo que
hace la aplicación hoy está en el [README](README.md); cómo funciona por dentro, en la
[guía detallada](docs/GUIA.md).

## Qué cambia en 3.9.7

**Publicar en un repositorio de GitHub creado con SHA-256 ya funciona, y la app deja de culpar a
«alguien más».**

- Al publicar en un repositorio recién creado en GitHub, con solo la licencia dentro, la app
  decía «GitHub rechazó el push: alguien más subió algo mientras publicabas», aunque nadie más
  estaba subiendo nada, y volver a publicar fallaba igual todas las veces. La causa: desde el 3
  de diciembre de 2026 GitHub deja crear repositorios con SHA-256 (en vista previa; por defecto
  sigue siendo SHA-1), y ese repositorio se había creado así, mientras que el de la carpeta era
  SHA-1. Son dos formas de nombrar los commits, y git no puede traer ni subir commits entre
  repositorios de formatos distintos: el `git fetch` del paso 9 respondió «mismatched
  algorithms: client sha1; server sha256».
- El fallo de la app: hasta la 3.9.6, la publicación tomaba CUALQUIER fallo de ese `git fetch`
  por «la rama aún no existe en GitHub» y seguía como si GitHub estuviera vacío. El push lo
  rechazaba con «fetch first» (GitHub tenía un commit que aquí no se podía tener), y el
  traductor de errores daba por hecho que alguien había subido algo entre medias.
- Ahora, en «Preparando el repositorio local…» y antes de escribir nada, la app pregunta a
  GitHub su formato (`core/objectformat.py`: `git ls-remote` con la traza del protocolo; si
  GitHub tiene commits, lo dice el largo de sus identificadores; si está vacío, lo que anuncia).
  Si no coincide con el de la carpeta, lo explica y pregunta si convierte el repositorio de la
  carpeta: una ventana nueva en la interfaz, «s/N» en la terminal (con `--yes`, sí). La
  publicación automática nunca convierte: se pausa y pide publicar una vez a mano. Una carpeta
  que aún no es repositorio nace directamente con el formato de GitHub (sin preguntar: no hay
  historial que convertir).
- La conversión (`core/convertformat.py`) no lee ni toca ningún archivo de la carpeta. Pasa el
  historial entero con `git fast-export | git fast-import` a un repositorio nuevo dentro de
  `.git`: ramas, etiquetas, autores, fechas y mensajes; la lista de «git stash» con sus
  mensajes; y las marcas «assume unchanged» y «skip worktree» del índice (sin ellas, la
  publicación subiría lo que pediste que git no mirara). Las copias de lo que hay en GitHub
  (`refs/remotes`) no se convierten: la publicación las vuelve a traer. Antes de cambiar nada
  comprueba el resultado: las mismas ramas y etiquetas, cada una del mismo tipo y apuntando a
  lo mismo (con sus fechas y su asunto), los mismos commits en total y en cada rama, y en el
  último commit, archivo por archivo, el mismo contenido, más autores, fechas y mensaje
  completo. Después cambia las
  piezas apuntando cada paso en un diario antes de darlo: si algo falla, todo vuelve a como
  estaba; si el programa se cierra a mitad (o se va la luz), la siguiente publicación o «Traer
  cambios» lo deshace, y deshacer también se apunta paso a paso. El repositorio anterior queda
  entero en `.git/gitpush-respaldo-sha1-FECHA`, con un `LEEME.txt` que dice cómo clonarlo.
  Cambian los identificadores de los commits, y las firmas se quitan (se hicieron sobre los
  identificadores viejos). Un cerrojo del sistema (`core/interlock.py`) impide que dos
  publicaciones conviertan la misma carpeta a la vez. Si algo falla antes de cambiar ninguna
  pieza, el mensaje lo dice siempre («No he tocado nada») y, si fue una orden de git, cuál.
- No se convierte, y se explica sin tocar nada, cuando no sería seguro: submódulos en la
  historia, notas de git, sustituciones (`git replace` o injertos), worktrees enlazados, una
  copia superficial o parcial, sparse checkout, ramas guardadas en reftable, archivos de Git
  LFS sin Git LFS instalado, una operación de git a medias u otro programa de git trabajando.
  Siempre se ofrece la otra salida: crear otro repositorio en GitHub con el formato de la
  carpeta.
- Solo «esa rama no existe» cuenta como primera publicación. Cualquier otro fallo al consultar
  GitHub (formatos distintos, credenciales, red, un repositorio que no existe) para la
  publicación antes del commit y dice por qué. «Traer cambios» explica el formato (y propone
  clonar en una carpeta nueva) y «Publicar versión» dice el motivo de verdad (sin red, otro
  formato) en lugar de «GitHub aún no tiene tu última versión».
- El push: «alguien más subió algo» sale solo cuando git dice eso de verdad («fetch first»,
  «non-fast-forward»). Un «[remote rejected]» se explica como la regla que es: rama protegida,
  correo privado, protección de secretos o cualquier otra regla del repositorio (con su motivo).
- Comprobado contra el repositorio del aviso, solo leyendo (sin subir nada): con la carpeta en
  SHA-1, `git fetch` da exactamente aquel error; convertida, trae la licencia de GitHub y se
  combina con lo de la carpeta.
- Salió al probarlo así: con una ruta relativa (`publish .` en la terminal), la conversión habría
  dejado una carpeta suelta dentro del proyecto. Ahora trabaja siempre con rutas absolutas, y
  una prueba lo vigila.
- Una prueba de Windows llevaba escrito un token de ejemplo; ahora se arma al ejecutar, como en
  todas las demás (ningún archivo del proyecto lleva nada con forma de token).
- 215 pruebas nuevas (2482 en total). Los archivos de la carpeta se comparan byte a byte y con
  su fecha de modificación; SHA-1 → SHA-256 → SHA-1 devuelve exactamente los mismos
  identificadores; cuando no es seguro convertir, `.git` queda byte a byte; un fallo en cada
  paso y un corte de luz antes y después de cada pieza (también a mitad de deshacer y justo
  después) acaban con todo como estaba; cada orden de git que prepara o cambia algo, si falla,
  para y dice cuál; un git que no contesta a una pregunta («¿hay notas?», «¿qué marcas hay?»)
  para en vez de tomarlo por «no»; un fast-export que no termina se para; un mensaje que no es
  UTF-8 se compara byte a byte; un diario manipulado no puede mover nada de fuera de `.git`; y
  el caso del aviso, de punta a punta, en la interfaz y en la terminal. Las tablas revisadas de
  «qué pasa si falla cada orden» al publicar incluyen los pasos nuevos (y el fetch que ahora
  para). Las zonas delicadas suman los tres módulos nuevos (27 archivos, ejecutados enteros por
  las pruebas) y 586 roturas automáticas más que en la 3.9.6, en ellos y en lo que cambió al
  publicar, al traer y al leer los errores de git: 576 detectadas, 10 aceptadas como
  equivalentes (cada una con su motivo). Las de publicar se volvieron a probar todas, también
  las de lo que no cambió. Y 39 mutaciones nuevas en el lote escrito a mano (439, todas
  detectadas).

## Qué cambia en 3.9.6

**La descarga de issues ya no depende de un campo que GitHub va a quitar.**

- Sale de repasar la 3.9.5 contra el esquema de GraphQL más reciente que publica GitHub (el de
  noviembre de 2026; la 3.9.5 se había comprobado contra uno de 2024). La consulta seguía
  siendo válida, pero pedía el id de cada revisión con `PullRequestReview.databaseId`, que
  GitHub tiene marcado para quitar desde el 1 de julio de 2024: es un entero de 32 bits, y los
  ids de las revisiones ya no caben en él. Hoy GitHub todavía lo acepta. El día que lo quite,
  rechazaría toda consulta que pida revisiones («Field 'databaseId' doesn't exist on type
  'PullRequestReview'») y todo iría uno a uno por REST: el mismo aviso y la misma lentitud que
  arregló la 3.9.5.
- Ahora el id se pide con `fullDatabaseId`, el campo que GitHub da en su lugar (llega escrito
  como texto y vale para cualquier tamaño). Es el mismo número que da REST, el que une cada
  revisión con sus comentarios en el código. Si alguna vez una revisión llegara sin id, no se
  guarda a medias: las revisiones de ese pull request se piden por REST, que siempre lo da.
- De cada issue se dejó de pedir un campo (`__typename`) que nadie leía.
- Comprobado contra el esquema de GitHub (el de 2024 y el de noviembre de 2026): las 17 formas
  posibles de la consulta son válidas y ninguna usa ya un campo marcado para quitar. Además,
  6.000 respuestas al azar, válidas según ese esquema (a ratos sin nada de lo que GitHub puede
  dejar sin valor), pasan por el código que las lee sin un solo error.
- Una descarga a medias de la 3.9.4 o de la 3.9.5 la termina esta versión por lotes, y el TXT
  es byte a byte el de descargarlo todo por REST (probado con las dos, de punta a punta).
- Por qué tampoco lo vieron las pruebas: desde la 3.9.5 el GitHub de mentira leía bien la
  consulta, pero no sabía qué campos existen, y daba siempre los mismos, se pidieran o no. Ahora
  (`tests/fakegraphql.py`) hace lo que GitHub: valida cada consulta contra su esquema antes de
  ejecutarla (un campo que no existe, un argumento de más o de otro tipo, llaves donde no van,
  una variable sin declarar… la rechazan entera) y da EXACTAMENTE lo que se pide. Su esquema es
  la parte del de GitHub que usa la app, igual que el suyo campo a campo y argumento a
  argumento (65 campos y 29 argumentos comprobados contra él), menos `databaseId`: pedirlo
  falla ya en las pruebas (9 fallaban antes del arreglo). El validador se contrastó con
  graphql-core sobre más de 30.000 consultas estropeadas al azar: el mismo veredicto en todas,
  salvo en dos clases de consulta en las que el de aquí es más estricto.
- El lector de GraphQL de las pruebas (`tests/graphqlsyntax.py`) ahora saca el árbol de la
  consulta. Contrastado con graphql-core sobre 981.000 consultas estropeadas al azar: el mismo
  veredicto en todas y, en las 149.000 que seguían siendo válidas, el mismo árbol.
- Pruebas nuevas, además de las del GitHub de mentira (`test_fakegraphql.py`): lo que se guarda
  de cada revisión, commit y mención es lo mismo por REST y por GraphQL campo a campo (no solo
  el TXT); de la respuesta no queda ni un campo sin leer; y quitando de la consulta, de uno en
  uno, cada uno de los 34 campos que pide, las pruebas lo notan en los 34. Las revisiones del
  repositorio de pruebas tienen ahora ids como los de verdad (mayores de 2³¹). Y 7 mutaciones
  nuevas en el lote escrito a mano (400).

## Qué cambia en 3.9.5

**Los issues y pull requests ya no se descargan uno a uno.**

- Al descargar los issues y pull requests de un repositorio grande (ghidra), salía el aviso
  «GraphQL no se pudo usar: GitHub no acepta la consulta GraphQL: Expected NAME, actual: (none)
  ("") at [1, 4305]». Ese mensaje es el de un texto que se acaba con algo sin cerrar: a la parte
  de la consulta que pide las menciones (dónde se enlazó cada issue o pull request) le faltaba
  una llave de cierre. Estaba así desde la 3.6.0, cuando llegaron los lotes por GraphQL. Toda
  consulta que pedía menciones salía rechazada (y un issue solo entra en un lote por sus
  menciones), así que todo lo de cada issue y pull request iba uno a uno por REST: con ghidra,
  más de 12.000 consultas contra las 5.000 por hora que da GitHub. El TXT salía igual de
  completo; solo tardaba muchísimo más.
- Las llaves de la consulta ya no se escriben a mano: cada `{ … }` lo arma una sola función
  (`_block` en `ghgraphql.py`), que pone siempre las dos y no deja escribir un bloque vacío
  (tampoco eso lo acepta GitHub). La consulta que sale es la de antes con la llave que faltaba,
  comprobada contra el esquema de GraphQL que publica GitHub, todas las combinaciones posibles.
- Una descarga a medias sigue donde iba: al pegar el mismo enlace, la ventana avisa de ella y
  marca sus opciones, y lo que falta va por lotes. Probado de punta a punta: una descarga
  empezada con la 3.9.4 (rechazada y yendo por REST) y detenida a mitad la termina esta versión
  con una sola consulta GraphQL y ninguna uno a uno, y el TXT es byte a byte el de descargarlo
  todo por REST.
- Por qué no lo vieron las pruebas: el GitHub de mentira contra el que se prueba la descarga
  leía las consultas con expresiones regulares, que no notan una llave de menos. Ahora las lee
  con la gramática de GraphQL (`tests/graphqlsyntax.py`, sin dependencias) y rechaza lo mal
  escrito antes que nada, como GitHub (el aviso de una llave sin cerrar sale idéntico al suyo).
  Ese lector se contrastó con graphql-core (la referencia en Python de la especificación) sobre
  540.000 consultas estropeadas al azar: el mismo veredicto en todas.
- Pruebas nuevas: `test_graphqlsyntax.py` (lo que admite la gramática y lo que no, y dónde
  señala cada fallo), `test_ghquery.py` (toda consulta posible, bien escrita y con cada
  fragmento definido una vez y usado) y dos de punta a punta en `test_ghfast.py`: con la llave
  de menos de antes, lo que falta va por REST a la primera y el aviso trae el mensaje de GitHub;
  con la consulta de ahora, ni aviso ni nada uno a uno. Con la llave de menos de antes fallan 25
  pruebas. Y 5 mutaciones nuevas en el lote escrito a mano (393).

## Qué cambia en 3.9.4

**Construir el programa ya no se para por un `typing` antiguo.**

- Al construir con doble clic en `tools/construir_exe.py` con un Python 3.14, PyInstaller se
  negó a seguir: «The 'typing' package is an obsolete backport of a standard library package and
  is incompatible with PyInstaller». Ese Python tenía instalado `typing`, una copia antigua (de
  cuando Python aún no lo traía) de un módulo que hoy viene de serie. Python usa siempre el suyo,
  así que esa copia no la usa nada, pero PyInstaller no construye mientras esté instalada. Lo
  mismo pasa con `enum34` y `pathlib`.
- Ahora `construir_exe.py` lo comprueba antes de empezar (con la misma lista que PyInstaller),
  explica en español qué es y por qué estorba, y se ofrece a desinstalarla con el mismo Python
  que va a construir. Solo lo hace si contestas que sí; sin nadie delante que pueda contestar (en
  GitHub), no pregunta y escribe la orden. En un Python de conda solo dice la orden de conda
  (`conda remove`), porque desde aquí conda puede no estar a mano.
- Probado con un `typing` 3.7.4.1 de verdad, instalado donde lo deja pip (detrás de la
  biblioteca estándar, como en el Python donde falló), y el PyInstaller de verdad: lo detecta, lo
  desinstala tras el «sí» y construye el programa.
- Pruebas nuevas en `tests/test_construir_exe.py` (de 77 a 94): lo que encuentra, la orden de pip
  o de conda, que sin un «sí» no se desinstala nada, y el archivo ejecutado de verdad con un
  `typing` antiguo de mentira (solo su ficha de paquete), que se para antes de llamar a
  PyInstaller. Las pruebas que ejecutan el archivo de verdad lo hacen ahora sin el site-packages
  del equipo (`python -S`): lo que tenga instalado quien las ejecuta no cambia el resultado. Y 1
  mutación nueva en el lote escrito a mano (388).

## Qué cambia en 3.9.3

**«Aplicar zip» ya no se congela al revisar.**

- Con un zip de un proyecto web normal (unos 800 archivos: 27 que cambian, 5 nuevos y 321 que ya
  no vienen en el zip), la ventana se quedaba parada unos 4 segundos al terminar de revisar, y
  casi medio segundo más cada vez que se volvía a revisar. Lo lento no era comparar el zip con la
  carpeta (eso ya iba en otro hilo, y tarda unas décimas): era pintar la lista. Cada fila eran
  cinco widgets de customtkinter (el marco redondeado, la etiqueta, la ruta, la casilla y el
  botón), y cada uno es un lienzo de Tk con sus formas dibujadas: con 300 filas, unos 1.200.
- Ahora la lista entera es UN lienzo que solo dibuja las filas que se ven (y unas pocas más);
  al desplazarla, se borran las que salen y se dibujan las que entran. Con esos mismos archivos,
  la revisión completa pasa de casi 5 segundos a unas dos décimas, y el mayor parón de la
  ventana, de 3,6 segundos a 15 milésimas (medido en Linux con la ventana de verdad). Se ve
  igual que antes: las mismas etiquetas de color, la misma casilla y el mismo «Ver cambios», y el
  puntero cambia sobre lo que se puede pulsar.
- **Todas las filas se pueden marcar.** Antes se enseñaban 300 como mucho, y del resto la
  ventana decía «no se pueden marcar desde aquí». Ahora salen todas.
- La lista ocupa lo que queda de la ventana bajo las tarjetas. En una pantalla baja (como una de
  728 píxeles de alto) ocupa todo el alto visible: la rueda primero desplaza la ventana hasta que
  la lista se ve entera y luego sus filas; al subir, al revés. Así nunca se mueven filas medio
  tapadas.
- Lo mismo en «📥 Aplicar TXT», que tenía el mismo límite de 300 filas y la misma espera.
- Revisar también lee menos el disco. Para no crear «main.py» junto a un «Main.py» que ya
  existe, cada archivo miraba qué hay en cada carpeta de su ruta, y lo leía de nuevo cada vez: con
  400 archivos en una carpeta, 400 lecturas de esa carpeta. Ahora cada carpeta se lee una vez por
  revisión: con el proyecto de arriba, de 1.410 lecturas a 8. En Windows leer una carpeta suele
  ser bastante más lento, así que allí se nota más. Solo vale mientras se revisa, que no escribe
  nada: al aplicar se vuelve a mirar el disco, y lo que cambió entre medias se sigue detectando.
- Pruebas nuevas: `test_listlayout.py` (la geometría de la lista, con miles de casos al azar
  comparados con la cuenta fila a fila), `test_ui_filelist.py` (solo se dibuja lo que se ve,
  cada clic marca su fila, la rueda, el alto), `test_folder_listings.py` (con lo leído
  recordado, exactamente las mismas respuestas que sin ello, y al aplicar no se usa) y las de
  las dos ventanas. `test_tk_collisions.py` vigila ahora también los nombres internos de
  customtkinter (la lista chocó con uno mientras se hacía). Y 5 mutaciones nuevas en el lote
  escrito a mano (387).

## Qué cambia en 3.9.2

**Construir el programa con doble clic ya funciona.**

- Al abrir `tools/construir_exe.py` con doble clic en Windows, la ventana se cerraba sola sin
  dejar leer nada: si faltaba PyInstaller, el error salía y desaparecía en el mismo instante; y
  si todo iba bien, también se cerraba, sin decir dónde había quedado el programa. Ahora:
  - Antes de empezar comprueba que están PyInstaller y customtkinter. Si falta alguno, lo dice
    y pregunta si lo instala; solo lo instala si contestas que sí, y con el mismo Python que va
    a construir. Si no hay nadie delante para contestar (en GitHub), no pregunta: escribe la
    orden exacta para instalarlo.
  - Al terminar dice dónde está el programa y qué hacer con él (que para llevarlo a otro sitio
    hay que copiar su carpeta entera), y abre esa carpeta con el programa señalado.
  - Con doble clic, la ventana espera a que pulses Enter antes de cerrarse, también tras un
    error, una opción mal escrita o Ctrl+C. Desde una terminal no espera (la terminal ya se
    queda abierta): lo distingue mirando qué programas comparten la consola.
- Todo lo que genera queda en `dist/` (el programa y, con `--paquete`, el archivo para subir)
  y en `build/` (el trabajo de PyInstaller y su receta `.spec`, que antes quedaba suelta en el
  proyecto). Las dos carpetas llevan un `.gitignore` que le dice a Git que no las suba: si no,
  al publicar el proyecto, también con GitPush Studio, se subirían decenas de megas de programa
  construido. Un `.gitignore` que ya estuviera ahí no se toca. Lo que dejó la 3.9.1 en la raíz
  del proyecto (`GitPush Studio.spec` y, si usaste `--paquete`, los archivos `GitPush-Studio-…`)
  no se borra solo: puedes borrarlo tú.
- En GitHub, el último mensaje de la construcción de Windows («✔ Listo para subir») podía
  tumbarla ya terminada: allí la salida va a un registro en cp1252, que no tiene ese signo.
  Ahora sale «?» en su lugar, como en las demás herramientas de `tools/`.
- Pruebas nuevas en `tests/test_construir_exe.py` (de 22 a 77): lo que falta y la pregunta (sin
  un «sí» no se instala nada), cuándo es un doble clic (con una consola de Windows de mentira),
  que con doble clic espera tras cada tipo de fallo, que se abre la carpeta del programa, que
  Git no ve nada de lo generado, que empaquetar no toca nada más de `dist/`, y el archivo
  ejecutado de verdad, con un PyInstaller de mentira y la salida en cp1252, como en GitHub. Y 4
  mutaciones nuevas en el lote escrito a mano (382).

## Qué cambia en 3.9.1

**El programa listo para Windows, macOS y Linux** en cada versión publicada.

- El flujo de GitHub que hacía el `.exe` de Windows (`windows-exe.yml`) pasa a ser
  `binarios.yml` y hace los tres: `GitPush-Studio-windows.zip` (con «GitPush Studio.exe»),
  `GitPush-Studio-macos.zip` (con «GitPush Studio.app») y `GitPush-Studio-linux.tar.gz`. Se
  lanza al publicar una etiqueta `v…` (también con «🏷 Publicar versión») y adjunta los tres a
  esa versión. Cada programa solo se construye si antes pasan las pruebas en su sistema, y los
  tres se adjuntan juntos al final, o ninguno. El de Linux se hace en Ubuntu 22.04 para que
  arranque también en las distribuciones de esa época, no solo en las más nuevas; el de macOS,
  en un Mac con chip de Apple (M1 o posterior), y es para esos Mac.
- `tools/construir_exe.py` sirve para los tres sistemas: elige el icono de cada uno, no deja
  pedir un archivo único en macOS (allí lo que se abre es la `.app`) y, con `--paquete`, deja
  hecho el archivo que se sube (la `.app` de macOS, con `ditto`, que conserva sus enlaces
  internos; la carpeta de Linux, con sus permisos de ejecución).
- **El binario ya no se cierra nada más abrirse** cuando se construye con el Python de algunas
  distribuciones de Linux: PyInstaller metía `pkg_resources`, que el programa no usa y que allí
  viene sin sus dependencias. Ahora se deja fuera. Probado construyendo el de Linux, sacándolo
  de su `.tar.gz` y abriéndolo: arranca y enseña la ventana.
- El icono de macOS (`gitpush.icns`), dibujado como los demás por `tools/crear_icono.py`, sin
  librerías: un archivo ICNS escrito a mano con las imágenes PNG de 16 a 512 píxeles.
- Pruebas nuevas en `tests/test_construir_exe.py`: la orden de PyInstaller en cada sistema, el
  archivo que se sube (con carpetas de mentira), y que el flujo construye los tres, solo después
  de las pruebas y con permiso de escritura solo donde hace falta. Y en `test_desktop_extras.py`,
  que el `.icns` es válido.

## Qué cambia en 3.9.0

**Torre de control**: todos tus proyectos en una sola pantalla.

- «🗼 Torre de control…», la primera herramienta de la barra lateral: una fila por proyecto (los
  perfiles guardados y las carpetas de «Publicar varias carpetas» sin perfil, cada carpeta una
  sola vez) y cinco columnas: **Sin subir** (archivos que aún no están en GitHub), **GitHub** (si
  va por delante, si tu carpeta tiene commits por subir, o las dos cosas), **Web** (si la web
  de GitHub Pages responde, o si su última publicación falló), **Pruebas** (cómo acabó lo
  último de GitHub Actions en la rama) y **Secretos** (lo que la revisión de seguridad
  marcaría al publicar). Arriba, el resumen; cada celda se rellena en cuanto llega su
  resultado.
- Pulsar una celda explica abajo qué pasa y qué hacer, con el enlace para verlo en el
  navegador (la web, la ejecución que falló, el repositorio). «Abrir» carga el proyecto en el
  formulario. «Actualizar» vuelve a mirar (y recoge los perfiles nuevos); «Detener» no empieza
  nada más.
- **Solo mira, no cambia nada.** `git status` va con `--no-optional-locks` (uno normal reescribe
  el índice de tu carpeta en cuanto un archivo cambia de fecha), GitHub se consulta con
  `ls-remote` en vez de `fetch` y a la API solo se le hacen peticiones GET. No se abre ninguna
  ventana de credenciales, el token solo viaja si el perfil lo usa (y solo a github.com), y lo
  que no se puede saber se dice («Sin acceso», «Sin conexión») en vez de darlo por bueno.
- En la terminal: `python -m gitpush_studio.cli tower [--offline]`, que sale con 1 si algo
  merece atención (para usarlo en un script).
- Pruebas nuevas: `tests/test_tower.py` (con repositorios de verdad y la API de GitHub
  simulada, y una foto completa —contenido, fecha y permisos de cada archivo— de la carpeta,
  su `.git` y el remoto antes y después de todas las comprobaciones) y `tests/test_ui_tower.py`
  (la ventana y la terminal). Entre las dos ejecutan todas las líneas de los dos módulos
  nuevos. Y 7 mutaciones más en el lote escrito a mano (378, todas detectadas) para lo que hace
  que la torre solo mire.

## Qué cambia en 3.8.2

**Marcar o desmarcar todos los avisos de una vez** en la revisión de seguridad.

- Cada grupo de la revisión («Archivos grandes», «Posibles secretos») lleva, si tiene más de
  un aviso, los botones «Marcar todos» y «Desmarcar todos». Solo tocan las casillas de su
  grupo: decidir sobre los secretos no cambia los archivos grandes. Con veinte avisos ya no
  hace falta ir casilla a casilla.
- El título de cada grupo dice cuántos tiene marcados («marcados: 3 de 4») y se pone al día
  con cada casilla. El botón que ahora no haría nada (todo marcado, o nada) se ve apagado, con
  el texto tenue: el gris de siempre de esos botones casi no se distinguía del de uno apagado.
- El aviso de arriba ya no dice «1 de ellas parecen ejemplos»: con uno solo, «Una parece un
  ejemplo y viene sin marcar». Y al solo analizar («🛡 Analizar»), donde no está «Continuar
  igualmente», ya no pide pulsarlo: dice que se deje sin marcar.
- Pruebas nuevas (`tests/test_ui_review.py`) y tres mutaciones más en el lote escrito a mano
  (371, todas detectadas): que «Marcar todos» marque de verdad, que «Desmarcar todos»
  desmarque y que lo marcado llegue a la respuesta de la ventana.

## Qué cambia en 3.8.1

**El README enseña la aplicación**: capturas, cómo abrirla y cómo se usa.

- Las capturas están en `docs/capturas/`: la aplicación de verdad, con proyectos de demostración.
- Explica qué archivo abrir con doble clic (`GitPushStudio.pyw`, o `GitPushStudio.py` para ver
  la consola), qué instalar antes y cómo se usa paso a paso.
- El README se centra en qué es, cómo se ve, cómo se abre y cómo se usa. El detalle técnico
  pasa a `docs/GUIA.md` y el historial de versiones, a este archivo, sin perder nada por el camino.
- Tres detalles de la interfaz que se veían mal, cada uno con su prueba:
  - **Vista previa**: el texto de sus dos casillas se cortaba por el borde de la ventana (el
    texto de una casilla no se parte en líneas). Ahora cada casilla lleva una frase corta y,
    debajo, su explicación en una nota que sí se parte.
  - **Consolidar a TXT**: «Generar TXT» salía recortado con el tamaño inicial de la ventana,
    que ahora es un poco más ancha para que quepa la fila de botones entera.
  - **Aplicar zip**: el resumen de la revisión decía «1 nuevos» o «1 iguales»; ahora cada
    cuenta va en singular o en plural según toque.

## Qué cambia en 3.8.0

**Aplicar un zip como nueva versión.** Cuando te llega el proyecto entero en un zip (la versión
nueva, por ejemplo `mi-app_2.0.zip`), ya no hace falta descomprimirlo, copiarlo encima a mano y
adivinar qué sobra. Lo sueltas en la ventana (en Windows) o lo eliges en «📦 Aplicar zip…», y
la app:

- **reconoce la carpeta del proyecto**: entre la que usaste la última vez con ese zip, la del
  formulario y las de tus perfiles, la que ya tiene más archivos del zip (si dos tienen casi
  todos, la de la última vez), y dice por qué («ya tiene el 97 % de los archivos del zip»). Si
  no la reconoce, te la pide;
- **lo revisa sola** y enseña archivo a archivo qué cambia (con «Ver cambios», línea a línea),
  qué es nuevo, qué ya no viene en el zip y qué no se toca;
- **escribe byte a byte** lo que trae el zip. Lo que ya está igual no se toca, tampoco si solo
  cambian los finales de línea (`\r\n` de Windows frente a `\n`);
- **no borra nada que no marques uno a uno**: lo que ya no viene en el zip sale en su propio
  grupo, sin marcar. Y aun marcado, solo se borra si sigue idéntico a lo guardado en la copia;
- **no toca lo que ignoras** (el .gitignore, la lista privada, el cuadro de ignorar): tu `.env`
  o tus datos ni se pisan, ni se crean, ni se borran;
- **guarda antes una copia exacta** de lo que va a pisar o borrar: la rama «respaldo-…» de
  siempre, que se recupera desde «⏪ Versiones» (fuera de git, una carpeta en
  `~/.gitpush_studio/respaldos`);
- **avisa** de los archivos con cambios tuyos sin publicar, o que nunca se publicaron, antes
  de pisarlos o borrarlos;
- y luego, **«🚀 Publicar ahora»** lo sube con el mensaje de la versión sacado del README del
  zip («Versión 2.0: …», la primera frase de su sección «Qué cambia en 2.0»), pasando por la
  vista previa y la revisión de seguridad de siempre. La carpeta queda recordada para el
  próximo zip.

También desde la terminal: `python -m gitpush_studio.cli apply-zip RUTA VERSION.zip`, con
`--dry-run`, `--diff` y `--delete ARCHIVO` (uno por archivo).

Lo que no hace nunca, y cada punto tiene su prueba:

- escribir fuera de la carpeta, dentro de `.git` (sus ganchos son código que git ejecuta: se
  comprueba dos veces, al leer el zip y antes de decidir) o a través de un enlace; crear un
  enlace desde el zip; usar un archivo que el zip trae dos veces, cifrado o a la vez como
  archivo y como carpeta;
- escribir si algo cambió entre revisar y aplicar, en la carpeta o en el zip;
- dejar la carpeta a medias por un zip dañado: antes de escribir se descomprime entero lo que
  se va a escribir y se comprueba con su CRC;
- borrar después de que falle una escritura;
- pisar un archivo que se guarda mientras se aplica, o borrar uno que cambió después de la
  copia;
- dar por bueno lo que git no ha contestado: si no puede decir qué ignoras, no se decide nada.

Cómo se prueba: `tests/test_zipsource.py` (zips con nombres peligrosos, enlaces, cifrados,
repetidos, desproporcionados o dañados), `tests/test_apply_zip.py` (la foto completa de la
carpeta antes y después en cada caso, y cada una de las órdenes de git de revisar y aplicar
falla una vez sin que se pierda nada), `tests/test_zipproject.py` (la carpeta propuesta y el
mensaje) y `tests/test_ui_apply_zip.py` (la ventana). `core/apply_zip.py` y
`core/zipsource.py` pasan a ser zonas delicadas: las pruebas ejecutan todas sus líneas, y de
sus 399 roturas automáticas detectan 390 (las otras 9 dan igual, cada una con su motivo
escrito). Al principio sobrevivían 41 aun con todas las pruebas: 32 eran huecos de verdad (que
lo que es tuyo lo decida git y no un recorrido de la carpeta, que borrar sin escribir nada
también funcione, que un cambio durante la copia lo pare todo, que el zip quede cerrado después
de leerlo…) y ahora cada uno tiene su prueba. El lote escrito a mano suma 20 mutaciones más.

## Qué cambia en 3.7.1

**El token que escribes se guarda.** En «Publicar varias carpetas» el campo del token venía
relleno con el guardado, y si pegabas uno nuevo servía solo para esa publicación: al cerrar la
ventana y volver a abrirla aparecía otra vez el de antes —a menudo ya caducado— y publicar
fallaba con «el token no es válido o ha caducado». Pasaba igual al clonar, al clonar varios, al
publicar una versión y al activar Pages; solo «Crear repositorio» guardaba lo escrito.

Ahora las seis ventanas siguen la misma regla: **un token nuevo se guarda, salvo que GitHub
diga que no vale.**

- **Al pegarlo** se le pregunta a GitHub en segundo plano de quién es, y en cuanto lo acepta se
  guarda y se dice debajo del campo: «✔ Token guardado: es de la cuenta «tu-usuario»». La
  próxima vez es el que aparece, en esa ventana y en todas, y es el que usa la aplicación para
  publicar.
- **Si cierras la ventana enseguida** (o sin conexión), también se guarda, si tiene forma de
  token (`ghp_…`, `github_pat_…`): se cierre con «Cerrar», con la X o sola al terminar.
- **Lo que GitHub rechaza no se guarda**: se dice en rojo y sigue el que tenías, para que un
  token mal copiado no sustituya al que funciona.
- **Lo que no parece un token no se guarda ni se le manda a GitHub.** Si pegas por error tu
  contraseña (o el nombre de usuario) en ese campo, no sale de tu equipo.
- **Vaciar el campo no borra el token guardado.**
- **Al abrir, se comprueba el guardado**: si ya caducó, se avisa en ese momento («El token
  guardado ya no vale: pega uno nuevo»), no al pulsar «Publicar».
- En «Crear repositorio», «Recordar el token en este equipo» viene marcada siempre (antes,
  desmarcada si no había ninguno guardado, y el primero que escribías no se guardaba).
  Desmarcarla sigue siendo la forma de no dejarlo en el equipo.

El token se sigue guardando donde siempre: cifrado con tu cuenta de Windows (DPAPI), en el
Llavero de macOS o en el llavero de Linux.

Cómo se prueba: `tests/test_ui_tokens.py` abre las seis ventanas y comprueba en cada una que
un token nuevo se guarda y vuelve a aparecer, también cerrando justo después de pegarlo; y que
lo rechazado, una contraseña pegada por error o un campo vacío no tocan el guardado (con un
GitHub falso: ninguna prueba sale a la red). Esas mismas pruebas, contra la ventana de la
3.7.0, fallan. La decisión de qué se guarda (`core/ghtoken.py`) pasa a ser una zona delicada:
las pruebas tienen que ejecutar todas sus líneas y detectar cualquier rotura automática (son
31, y se detectan todas). Lo que hace la ventana tiene además 10 mutaciones escritas a mano en
el lote de seguridad (perder el token al cerrar, guardar uno rechazado, mandar una contraseña a
GitHub, borrar el guardado con el campo vacío…), y las 10 se detectan.

De paso: las pruebas que guardan un token ya no pueden tocar el de verdad. En macOS y Linux el
token vive en el llavero del sistema bajo un nombre fijo, y una prueba que guardara uno falso
habría sustituido el de quien las ejecuta; ahora cada ejecución de las pruebas usa una entrada
propia y la borra al terminar. (En Windows no pasaba: el token va cifrado dentro de la
configuración, que las pruebas ya apartaban.)

## Qué cambia en 3.7

No hay funciones nuevas. Esta versión se ha dedicado a una sola pregunta: **¿qué pasa si el
código que borra y sobrescribe archivos tiene un fallo, y cómo se sabría?** La respuesta
honesta en la 3.6.2 era «en parte no se sabría»: había 374 líneas de ese código que
ninguna prueba ejecutaba (entre ellas, las que borran lo que GitHub borró al traer cambios, y
el borrado de la carpeta tras una clonación fallida), y las pruebas en Windows solo se
ejecutaban al publicar una etiqueta, sin impedir nada si fallaban.

### Lo que apareció al probarlo, ya corregido

- **Nada se toca a través de un enlace.** Si una carpeta del proyecto se había cambiado por
  un enlace simbólico a otra (los datos movidos a otro disco, por ejemplo), el sistema enseña
  lo de dentro como si siguiera en el proyecto, y la aplicación se lo creía:
  - «Traer cambios» **borraba en la otra carpeta** lo que en GitHub se había borrado;
  - recuperar un respaldo **borraba y escribía en la otra carpeta**;
  - la copia de seguridad se llevaba los archivos del otro lado como si fueran del proyecto.

  Ahora se hace lo que hace git: lo que hay al otro lado de un enlace no es de esta carpeta.
  No se borra, no se escribe y no se copia; lo que GitHub cambió o añadió «ahí dentro» es un
  choque y no se toca nada.
- **Al publicar, lo excluido que vuelve a su sitio nunca atraviesa un enlace que venga de
  GitHub.** En modo agregar/editar, los archivos excluidos que GitHub también tiene se apartan
  mientras se combina y vuelven después. Si el repositorio traía un *enlace* donde tú tenías
  una carpeta, tu archivo excluido (un `claves.txt`) acababa **donde apuntara ese enlace**,
  que lo decide el repositorio y no tú. Ahora se queda donde se apartó, intacto, con su copia
  en la rama de respaldo, y se avisa.
- **Una clonación que falla ya no borra la carpeta de destino.** Se clonaba directamente en
  el destino y, si algo fallaba o se pulsaba «Detener», se borraba esa carpeta entera. Con dos
  repositorios del mismo nombre en una descarga múltiple, el fallo de uno se llevaba la copia
  del otro. Ahora se clona en una carpeta temporal al lado y solo al terminar se pone en su
  sitio (como ya hacían las instantáneas): lo único que se borra es esa carpeta temporal.
- **Si la lista de lo que no se publica no se puede leer, no se publica.** Antes se seguía
  como si estuviera vacía (y git, que tampoco podía leerla, subía lo que excluía).
- **Un submódulo que llega al traer cambios se queda con su carpeta.** Sin ella, git lo veía
  «borrado» y la siguiente publicación lo quitaba de GitHub sin que nadie lo pidiera.
- **Los patrones de ignorar con corchetes siguen las reglas de git, una a una**, y ninguno
  revienta. `[!]`, `[z-a]` o `[\]]` lanzaban una excepción; `[[:digit:]]` no se entendía (un
  archivo que git excluía podía entrar en el TXT); un corchete sin cerrar excluía del TXT un
  archivo que git sí publicaba. Comprobado contra git de verdad con 64 casos escritos a mano y
  400 al azar.
- **La línea de órdenes no se cae en Windows con la salida redirigida.** Con
  `… > registro.txt` (o una tarea programada), el primer «✔» lanzaba un error a mitad de la
  operación. Ahora sale un «?» y todo sigue.
- **Un archivo que no se deja borrar al traer cambios** (abierto en otro programa) ya no es un
  «error inesperado»: se dice cuál, y repetir la operación la termina.
- **Una copia clonada que una vez no se pudo poner al día ya no se queda atascada.** Si un
  archivo tuyo estaba en medio, la copia no se tocaba (bien), pero la descarga ya había movido
  la marca de «lo que había la última vez»; desde entonces, toda actualización contestaba
  «tiene commits propios; no la toco». Ahora la marca solo se mueve cuando la copia se ha
  puesto al día de verdad.

### «No lo sé» no es «no»: lo que pasaba si git fallaba a mitad

Las operaciones que cambian tu carpeta hablan con git decenas de veces, y cualquiera de esas
órdenes puede fallar: un antivirus que bloquea un archivo, el disco lleno, otro programa con
el índice abierto. La pregunta nueva de esta versión fue: **¿y si falla justo esa?** Para
contestarla se ejecuta cada operación tantas veces como órdenes de git lanza, sobre una
carpeta recién copiada, haciendo fallar UNA cada vez (428 ejecuciones en total; ver «Cómo se prueba
ahora»). Apareció un mismo error en varios sitios: cuando git no contestaba a una pregunta,
el fallo se tomaba por una respuesta («no hay nada», «no existe», «no cambia nada») y se
seguía adelante. Con un solo fallo de git, en el momento justo:

- **Un archivo ignorado tuyo se pisaba sin copia.** Para saber qué archivos sin rastrear
  (un `.env`, por ejemplo) va a pisar la versión que llega, se le pregunta a git qué trae
  esa versión. Si la pregunta fallaba se daba por «no pisa nada»: no entraban en la copia de
  seguridad, y se pisaban. Pasaba al traer cambios, en el modo espejo, al volver a una
  versión, al publicar en modo agregar/editar y al poner al día una copia clonada (que no
  hace copia: ahí la única protección era esa pregunta).
- **La copia de seguridad podía salir incompleta sin avisar.** Si git no conseguía listar lo
  rastreado (o lo no rastreado), la copia se hacía sin ello, se daba por buena, y después se
  pisaban los archivos. Tus cambios sin publicar en esos archivos no quedaban en ningún
  sitio.
- **Tus commits sin publicar se quedaban sin rama.** En modo espejo, si fallaba la pregunta
  «¿cuál es tu commit actual?» se entendía «todavía no hay ninguno», no se colgaban del
  respaldo, y la rama pasaba a ser la de GitHub.
- **Un respaldo se restauraba como si fuera una versión.** Un respaldo se recupera SIN
  commit, porque puede guardar lo que nunca se publicó (un `.env` ignorado). Si fallaba la
  lista de ramas, se tomaba por una versión cualquiera y se restauraba CON commit: ese `.env`
  habría salido en la siguiente publicación.
- **Publicar subía lo que mandaste excluir.** Si git no conseguía dejar de rastrear un
  archivo excluido (desde el cuadro de ignorar, o desde la revisión de seguridad con «Ignorar
  marcados»), la publicación seguía y lo subía. Lo mismo con los archivos que el cuadro deja
  fuera y un «!» del `.gitignore` vuelve a incluir, si fallaba cualquiera de las dos
  preguntas con las que se localizan.
- **La vista previa se saltaba.** Si git no podía calcular qué iba a cambiar en GitHub se
  enseñaba «nada que cambiar» y se subía sin preguntar.
- **No se preguntaba «¿en cuál de los dos repositorios?».** Si fallaba la consulta del
  remoto de la carpeta se entendía «no tiene», y una carpeta conectada a un repositorio se
  publicaba en el otro, también en la publicación automática.
- **Una rama local con el nombre de destino se perdía.** Al publicar en «main» desde otra
  rama, la «main» que ya existiera se guarda antes con otro nombre; si fallaba la lista de
  ramas se daba por «no existe» y se le pasaba por encima.
- **«¿Hay conflictos sin resolver?»** se contestaba «no» si git no podía mirar.

Todo eso está corregido con una sola regla: **una pregunta de la que depende qué se guarda,
qué se pisa o qué se publica, si git no la contesta, detiene la operación antes de tocar
nada.** Solo se sigue cuando hay otro camino igual de seguro (guardar los archivos uno a uno
si falla el lote, combinar en una copia temporal si falla hacerlo en memoria) o cuando lo que
falla es la limpieza del final, con todo lo importante ya hecho.

Ninguno de estos casos se había visto en un uso real, que se sepa: hace falta que git falle
en una orden concreta. Pero son exactamente los fallos que no avisan.

### Lo que nadie defendía (lo dijeron las mutaciones)

Romper el código línea a línea no encontró más fallos en lo que la aplicación hace, pero sí
sitios donde un fallo futuro no se habría notado: el código estaba bien y **ninguna prueba lo
defendía**. Ahora sí:

- **Recuperar un respaldo de una versión anterior de la aplicación.** Si git no llegaba a
  escribir los archivos, ninguna prueba habría notado que se dijera «recuperado» sin serlo.
- **Traer cambios cuando GitHub solo modificó archivos** (sin ninguno nuevo). Si git no
  apuntaba las versiones nuevas y nadie lo comprobaba, en la carpeta se escribirían las
  viejas con la rama ya en la versión nueva: los cambios de GitHub «deshechos» por ti sin
  haber tocado nada, listos para publicarse así.
- **La copia de seguridad con nombres raros.** Un archivo cuyo nombre empieza por comillas o
  acaba en retorno de carro, junto a otro con el nombre «limpio», tiene que guardarse con SU
  contenido y no con el del otro.
- **La revisión de seguridad.** Con «Subir con Git LFS», lo demás que estuviera marcado se
  queda fuera; «Continuar» no esconde nada aunque hubiera algo marcado; «Detener» con la
  pregunta (o con la vista previa) abierta no aplica lo marcado; en automático no se pregunta.
- **El TXT en una subcarpeta**: su temporal de escritura (medio proyecto dentro, si hubo un
  cierre brusco) también queda fuera de la publicación allí, no solo en la raíz.
- **Un repositorio anidado que se cuela** en lo que se va a subir y no se puede sacar: se
  para, en vez de publicar una carpeta que en GitHub no se abre.
- **Lo que el registro dice sobre lo que queda fuera** («vuelve a publicarse…», «siguen
  fuera…») es lo que se lee para saber qué se publica: está fijado frase a frase.
- **Las instantáneas**: la versión anterior vuelve a su sitio también donde renombrar sobre
  una carpeta vacía falla (Windows); lo que se detiene no sigue descargando; no quedan
  archivos temporales ni abiertos, acabe como acabe.

De paso apareció código que no hacía nada (una condición que no cambiaba el camino al
descargar una instantánea, una anotación que nadie volvía a leer al esconder lo marcado en la
revisión): quitado.

### Cómo se prueba ahora

- **Cada orden de git falla una vez** (`tests/test_git_faults.py` y
  `tests/test_git_faults_publish.py`). Son 17 operaciones: traer cambios (con y sin commits tuyos,
  con choques, con un git antiguo), el modo espejo, volver a una versión, recuperar un
  respaldo, poner al día una copia clonada, aplicar un TXT y publicar (espejo, agregar/editar,
  tras la revisión de seguridad, por primera vez, sobre otra rama). Cada una se ejecuta tantas
  veces como órdenes de git lanza, con una fallando cada vez, y siempre se comprueba lo mismo:
  no sale ninguna excepción; **no se pierde nada** (cada archivo que había sigue en su sitio,
  o está en una rama de respaldo, o en tu último commit); tus commits siguen colgando de
  alguna rama; un error deja todo como estaba o dice en qué rama quedó la copia; un «bien» es
  verdad; no quedan temporales. Al publicar, además: **lo excluido no llega a GitHub ni queda
  en un commit tuyo** (los archivos que no deben salir llevan una marca, y después de cada
  pasada se busca en todo lo que tiene el repositorio de destino), un «error» deja GitHub como
  estaba y un «bien» deja exactamente lo que debía. Y para cada operación está escrito, orden
  por orden, qué pasa si falla (se sigue, se para sin tocar nada, se para a medias con la
  copia hecha): si eso cambia, la prueba falla y enseña la tabla nueva para revisarla.
- **Zonas delicadas** (`tools/zonas_delicadas.json`): la lista de lo que borra o sobrescribe
  archivos y de lo que decide qué se publica (24 archivos). `python tools/cobertura.py
  --zonas` ejecuta la suite y **falla si queda una sola línea de esas zonas sin ejecutar**. Lo
  que de verdad no se puede ejecutar se marca en el propio código con su motivo
  (`# sin cubrir: …`): ahora mismo, una línea (la variante para Python anterior a 3.12).
- **Mutaciones automáticas** (`tools/mutaciones_auto.py`): rompe TODO lo que se puede romper
  de forma mecánica en esas zonas —cada condición del revés, cada «y» por «o», cada llamada
  suelta quitada, cada `except` que deja de capturar…— y comprueba que alguna prueba falla.
  Con esta versión son 3103 roturas: 3016 detectadas, 87 que dan igual (cada una con su
  motivo escrito) y ninguna sin detectar (ver «[Cómo se sabe que las pruebas sirven](docs/GUIA.md#cómo-se-sabe-que-las-pruebas-sirven-pruebas-de-mutación)»).
- **El lote escrito a mano** (`tools/mutaciones.py`) ya no rompe tu carpeta: cada trabajador
  usa una copia en una carpeta temporal, así que se ejecutan varias a la vez y un corte no
  deja nada roto. 368 mutaciones, todas detectadas.
- **Las pruebas no dependen de la configuración de git del equipo.** Se ejecutan con una
  configuración propia y vacía (sin identidad, sin firma), o con la que trae Git para Windows
  (`GITPUSH_PRUEBAS_GIT=windows`: finales de línea convertidos, sin enlaces simbólicos…), en
  cualquier sistema. Y ninguna escribe ya en tu configuración global.
- **Revisión estática sin instalar nada** (`tools/estatico.py`): nombres sin definir,
  importaciones que sobran, sintaxis posterior a Python 3.9, caracteres invisibles, y texto
  leído o escrito sin decir su codificación (en Windows no sería UTF-8).
- **GitHub Actions en cada cambio** (`.github/workflows/pruebas.yml`): la suite en Windows y
  en Linux, con Python 3.9 y 3.13, con las dos configuraciones de git, más la revisión
  estática y las zonas delicadas. Ningún paso está marcado como «puede fallar». El `.exe`
  solo se construye si las pruebas pasan en Windows.

Lo que **no** se ha podido comprobar desde aquí: las 8 pruebas de `tests/test_windows_only.py`
(el cifrado del token con DPAPI, archivos abiertos por otro programa, archivos de solo
lectura) están escritas sin un Windows delante. Se ejecutarán por primera vez en el flujo de
GitHub Actions; si alguna falla ahí, es una prueba mal escrita o un fallo real en Windows, y
en los dos casos conviene saberlo.

## Qué cambia en 3.6.2

### «Publicar varias carpetas» respeta lo que se ignora

En un lote, cada proyecto se publicaba con el cuadro «Archivos y carpetas a ignorar» de la
ventana principal y con nada más. Eso fallaba de tres maneras:

- **Lo que un proyecto dejaba fuera en su perfil se publicaba.** Si «dos» tenía en su perfil
  `notas/` y `secreto.txt`, en un lote con el cuadro de otro proyecto los dos acababan en
  GitHub. Ahora cada proyecto conserva lo suyo: lo del cuadro (para todos), lo de sus perfiles
  guardados (los de su misma carpeta) y lo que ya dejaba fuera.
- **Quitar una línea del cuadro no servía de nada**, y la línea volvía sola al cuadro al
  terminar. Ahora, si un proyecto deja fuera algo que ya no pide nadie, antes de publicar se
  pregunta, todos los proyectos en una misma lista («· dos: secreto.txt»), con «No» por
  defecto. «Sí»: vuelve a publicarse (con la vista previa lo ves antes en cada proyecto).
  «No»: sigue fuera y no se vuelve a preguntar; en el proyecto del formulario, vuelve al
  cuadro, como al publicarlo solo.
- **El diálogo solo decía cuántas líneas tenía el cuadro**, y la ventana principal queda
  bloqueada mientras está abierto: no había forma de ver ni de cambiar lo que se ignoraba. Ahora
  el cuadro está en el propio diálogo (es el mismo de la ventana principal: lo que escribas
  ahí se queda también allí), y cada fila dice cuánto deja fuera («🙈 3»); al pulsarlo se ve
  qué y de dónde viene («de sus perfiles: notas/; ya los dejaba fuera: secreto.txt»).

Además, lo que la revisión de seguridad o la vista previa dejan fuera durante un lote se
apuntaba buscando el proyecto por su **nombre**, que en el lote es el del repositorio: si
coincidía con el de un perfil de **otra** carpeta, iba a parar a ese perfil y al cuadro del
formulario. Ahora se busca por la carpeta, y queda apuntado como decidido (así el lote nunca
pregunta si vuelve a publicarse).

## Qué cambia en 3.6.1

### Las historias de cada issue, por GraphQL de verdad

Con token, la 3.6.0 pedía por GraphQL las menciones de cada issue (quién lo citó desde otro
issue o pull request) y comprobaba si la lista había venido entera comparando con `totalCount`.
Pero en la historia de un issue GitHub cuenta en `totalCount` **todo** lo que pasó en él
(comentarios, etiquetas, cierres…), aunque se pidan solo las menciones. Casi ninguna lista
«cabía», y casi todas se volvían a pedir **una a una por REST**: con ghidra, unas 8.600
consultas, más de las 5.000 por hora que da GitHub, y una hora de espera a mitad. Las pruebas
no lo vieron porque el GitHub falso contaba como esperaba el código.

- Que una lista vino entera lo dice ahora `pageInfo.hasNextPage`, la señal de paginación de
  siempre, que sí respeta el filtro. Sin esa señal, nada se da por entero (se pide por REST:
  mejor de más que perder algo).
- El GitHub falso de las pruebas cuenta ahora como GitHub (la historia entera en `totalCount`,
  solo los campos pedidos). Con él, el código de la 3.6.0 falla la prueba que lo exige.
- GraphQL solo se abandona si falla con **todo** en 3 lotes seguidos (antes, también contaban
  los lotes en los que nada cabía, que es normal), y fallos sueltos no lo hacen dejar.
- Si GraphQL no se puede usar (el token no lo permite, GitHub no lo acepta…), **se dice**, con
  el porqué, en la ventana, una vez en la consola y en `issues-txt`: todo va a ir más lento.
- Si la cuota de REST se agota pero GraphQL sigue (tiene su propia cuota), la ventana sigue
  diciendo hasta cuándo espera REST mientras lo demás avanza.

### Un commit en dos pull requests, o una mención a dos issues: en los dos

Las pruebas nuevas encontraron dos casos (desde la 3.4) en los que algo **faltaba** en el TXT:
el almacén no guarda dos entradas con el mismo identificador, y

- un commit se identificaba solo por su sha: si estaba en dos pull requests (uno cerrado y
  reabierto como otro, ramas apiladas…), salía solo en uno;
- una mención se identificaba por desde dónde y cuándo: un comentario que cita a dos issues a
  la vez («Arregla #23 y #31») creaba dos con el mismo identificador, y uno la perdía.

Ahora los dos llevan delante el número de su pull request o issue (y si a algo le faltara el
identificador de GitHub, uno sacado de su contenido: dos nunca se pisan). El almacén pasa al
formato 2: **una descarga a medias de la 3.6.0 se sigue** (la ventana lo dice) tirando solo lo
que ese formato podía haber guardado mal —los commits y las menciones, que se vuelven a pedir
por GraphQL en pocas consultas— y aprovechando todo lo demás.

**Si estabas descargando con la 3.6.0**: pulsa «Detener», abre la 3.6.1 y vuelve a pulsar; sigue
desde donde iba, con las mismas opciones ya marcadas.

**Medido** contra el GitHub falso con historias como las de GitHub, con un repositorio de la
forma de ghidra a escala 1/4 (2.141 issues y PR, 556 pull requests, con menciones, 50 ms por
consulta):

| | 3.6.0 | 3.6.1 |
|---|---|---|
| Consultas | 2.359 (2.159 uno a uno) | **218** (23 de GraphQL, 18 uno a uno) |
| Tiempo | 34 s | **6 s** |

y el TXT, idéntico. A escala real, unas 9.400 consultas frente a unas 870.

## Qué cambia en 3.6

### El historial de issues y PR, otra vez 2,5 veces más rápido (y con menos recursos)

La 3.5 ya iba por varias conexiones, pero por partes: primero un listado, luego otro, luego lo
de cada pull request; en cada cambio de parte quedaban conexiones paradas, y siempre eran 4.
Ahora:

- **Todo a la vez, por las mismas conexiones**: cada parte (los cinco listados, los lotes de
  GraphQL, lo que va uno a uno) es una *fuente* de consultas, y un planificador mantiene las
  conexiones llenas con las de todas, por prioridad. Lo de cada pull request empieza en cuanto
  se sabe qué pull requests hay, mientras siguen los comentarios y los eventos. GraphQL se
  queda con la mitad de las conexiones mientras haya listados esperando, y con todas si no
  (por ejemplo, al retomar una descarga con los listados ya hechos).
- **Tantas conexiones como aguante GitHub**: GitHub no dice cuántas consultas a la vez acepta.
  Se descubre como lo hace TCP con la red: se empieza con 4 y se sube poco a poco (hasta 8,
  `--workers`) mientras responda bien; si pide ir más despacio, se baja a la mitad, se espera lo
  que diga **en todas las conexiones**, y ya no se vuelve a subir hasta el número que lo provocó
  (cada aviso de GitHub cuesta una espera de un minuto). Cada consulta ocupa un puesto mientras
  va y viene, así que la bajada se nota al momento, también en las que solo reintentaban; y se
  reacciona una sola vez por tanda, no una por cada consulta de la misma ráfaga.
- **Lotes de GraphQL más grandes y mucho más pequeños**: cada issue o pull request va con TODO
  lo que le falta en un mismo alias (revisiones, commits y menciones juntas, no en lotes
  distintos), y los campos se escriben una vez, en fragmentos que cada alias solo nombra: lo
  que se envía a GitHub baja de 7,3 MB a 650 KB en un repositorio como ghidra. Cuántos van en
  cada consulta se ajusta solo, midiendo lo que tarda GitHub, para que cada una tarde unos
  pocos segundos (GitHub corta las que pasan de 10).
- **Menos escrituras en el disco**: lo descargado se confirma por tandas (como mucho cada medio
  segundo y siempre al parar), no página a página; en Windows cada confirmación espera al
  disco. Lo confirmado nunca queda a medias: si una página falla al guardarse, no entra ni ella
  ni su cursor.

**Medido** contra un GitHub falso con latencias por tipo de consulta parecidas a las de GitHub,
con un repositorio de la forma de ghidra (8.567 issues y PR, 2.222 pull requests) y menciones:

| | 3.5 | 3.6 |
|---|---|---|
| Descarga entera | 136 s, 998 consultas (261 GraphQL) | **55 s**, 818 consultas (89 GraphQL) |
| Retomar una descarga de la 3.4 a medias | 82 s, 307 consultas | **38 s**, 134 consultas |
| Enviado a GitHub | 7,3 MB | **0,65 MB** |
| CPU del programa | 4,9 s | **4,3 s** |

y el TXT (11,5 MB) sale idéntico byte a byte en todos los casos.

## Qué cambia en 3.5

### El historial de issues y PR, decenas de veces más rápido

En un repositorio grande la 3.4 tardaba horas: con ghidra (unos 8.600 issues y pull requests,
2.250 de ellos pull requests) pedía a GitHub **una consulta por cada pull request** para sus
revisiones, otra para sus commits y otra por cada issue para sus menciones —unas 13.700
consultas, una detrás de otra, más que las 5.000 por hora que da GitHub—. Ahora:

- **Por GraphQL, de 25 en 25**: con tu token, las revisiones y los commits de 25 pull requests
  van en UNA consulta (las menciones, de 50 issues en 50). Para esos 2.250 pull requests son
  unas 100 consultas en vez de 4.500, y de otra cuota (la de GraphQL), así que la de siempre
  no se agota. Lo que no cabe en una consulta (un pull request con más de 100 revisiones o
  commits) se pide entero por REST; un lote que GitHub no puede servir se parte en dos y se
  reintenta; y si GraphQL no se puede usar (sin token, o tu token no lo permite), todo va como
  antes, sin que se note más que en el tiempo.
- **Varias páginas a la vez**: en cuanto GitHub dice cuántas páginas tiene un listado (issues,
  comentarios, eventos…), el resto se pide por **4 conexiones a la vez** (`--workers N`, de 1
  a 8). Las que no lo dicen siguen de una en una.
- **Sin poder saltarse nada**: GitHub numera las páginas desde el principio del listado, así
  que si mientras tanto llega algo nuevo DELANTE, todo corre un puesto y, pidiendo páginas
  desordenadas, una podría quedarse sin leer. Por eso los listados por fecha ascendente
  (issues, comentarios) reciben lo nuevo al final y, al acabar, se vuelve a pedir la última
  página y lo que venga detrás; los eventos (que GitHub da del más reciente al más antiguo)
  van por tandas y tras cada una se comprueba que lo más reciente no cambió: si cambió, la
  tanda se vuelve a pedir en orden; y si el repositorio está muy activo en ese momento, se
  sigue de una en una. Al retomar, se vuelve a pedir la página anterior a la que faltaba.
  Todo esto está probado con novedades que llegan a mitad y páginas que llegan desordenadas.
- **El mismo TXT, byte a byte**: las pruebas comparan la descarga de siempre (REST, de una en
  una) con la nueva (GraphQL y en paralelo), también con lo que no cabe, con lotes que fallan,
  con GraphQL denegado y con bots (GraphQL los llama «dependabot» y REST «dependabot[bot]»; el
  TXT dice lo de siempre). Las cuentas borradas, que REST da como «ghost» y GraphQL a veces
  como nadie, salen siempre como «@ghost (cuenta eliminada)».
- **Educado con GitHub**: las conexiones de una descarga comparten lo que saben de los
  límites: si GitHub pide ir más despacio a una, o se acaba la cuota, esperan todas (no siguen
  lanzando consultas que GitHub rechazaría). «Detener» las para todas: cada una en cuanto
  termina la consulta que tenga en curso, y las esperas, al instante.
- **Tu descarga a medias sigue**: lo descargado con la 3.4 se aprovecha. Pulsa «Detener» (lo
  descargado se guarda), abre la 3.5 y vuelve a pulsar «Descargar»: sigue desde donde iba y
  pide por GraphQL solo lo que faltaba.
- **Avisa de lo que hay a medias**: una descarga solo se sigue con las mismas opciones con las
  que empezó (los commits y las menciones cambian lo que se guarda; con otras, empieza de
  cero). Por eso, al escribir el repositorio, la ventana dice si hay una descarga a medias
  —cuántos issues y PR tiene ya— y deja marcadas sus opciones; `issues-txt` lo avisa igual y
  dice qué opciones repetir. Para saberlo solo se LEE el almacén (en modo de solo lectura).

**Medido** contra un GitHub falso servido en local, con un repositorio de la forma de ghidra
(8.567 issues y PR, 2.222 pull requests, 25.591 comentarios, 25.644 eventos) y menciones: la
3.4 hizo **13.697 consultas** y la 3.5, **998** (261 de ellas por GraphQL), y los dos TXT
(11,5 MB) salen idénticos byte a byte. Con lo que tarda GitHub de verdad en responder (en una
descarga de ghidra, unos 2 segundos por consulta) eso es pasar de unas 8 horas a unos 10–20
minutos; una descarga de la 3.4 a medias, con los listados ya hechos, termina en minutos.

```
python -m gitpush_studio.cli issues-txt nationalsecurityagency/ghidra --mentions --utc
python -m gitpush_studio.cli issues-txt ana/app --workers 1 --no-graphql   # como en la 3.4
```

### Herramientas con desplazamiento

La lista «Herramientas» de la barra lateral tiene su propia barra de desplazamiento y reparte
el alto con la de perfiles: con más herramientas, o en una pantalla baja, ninguna queda
cortada abajo.

## Qué cambia en 3.4

### 3.4.1: las ventanas caben en pantallas pequeñas

En un portátil de 1366×768 (o con el escalado de Windows al 125 % o más) «Issues y PR a TXT»,
«Consolidar a TXT», «Aplicar TXT» y «Revisar historial» no cabían: sus botones quedaban cortados
abajo y no había forma de llegar a ellos. Ahora cada ventana se ajusta a la pantalla (también con
el escalado), los botones, la barra de progreso y el estado van siempre abajo y a la vista, y lo
que no cabe se desplaza con la rueda del ratón o la barra lateral.

### 🗂 Issues y pull requests a TXT (`issues-txt`)

En la barra lateral, «🗂 Issues y PR a TXT…» (o `issues-txt` en la terminal): todo lo que se
habló en un repositorio de GitHub —cada issue y cada pull request, abiertos y cerrados— en un
solo archivo de texto, en orden:

- **Quién y cuándo**: quién abrió cada uno y su relación con el repositorio (propietario,
  colaborador, primera contribución…); cada comentario y cada respuesta con su autor y su hora
  (con la diferencia con UTC); quién lo cerró, lo reabrió o lo fusionó y cuándo; las etiquetas
  que se pusieron y quitaron, las asignaciones, los cambios de título, los revisores pedidos, las
  referencias desde commits y, si se pide, las menciones desde otros issues y pull requests. Las
  cuentas borradas salen como «@ghost (cuenta eliminada)» y los bots, marcados.
- **Los pull requests enteros**: las ramas (y la bifurcación de la que vienen), las revisiones
  (aprobó, pidió cambios…), los comentarios en el código **en hilo** —archivo, línea, el trozo de
  código comentado y cada respuesta— dentro de la revisión en la que se hicieron, y los commits.
- **Rápido**: los listados de todo el repositorio de 100 en 100 (no una consulta por comentario),
  una sola conexión HTTPS que se reutiliza y respuestas comprimidas. Un repositorio con 1.000 pull
  requests son unas 2.000 consultas; con tu token GitHub da 5.000 por hora (sin token, 60).
- **No se pierde nada**: si GitHub pide esperar (se acabó la cuota de la hora, o «ve más
  despacio»), espera y sigue solo; si se corta la conexión, reintenta; si pulsas «Detener» o
  cierras, lo descargado se guarda y la próxima vez sigue desde ahí. El TXT sale idéntico al de
  una descarga de un tirón (está probado).
- **Inequívoco**: lo que escribió cada persona va con sangría, así que una línea que empieza en
  la primera columna siempre es del volcado (un comentario con «=====» o con «ISSUE #9 · …»
  nunca parece otro issue). Los caracteres de control se neutralizan y los que invierten el
  sentido del texto se escriben a la vista. La última línea, «FIN DEL HISTORIAL», dice que el
  archivo está completo.
- **Seguro**: el token solo va a la API de GitHub (nunca a una redirección ni a un enlace de otro
  servidor); funciona detrás del proxy del sistema; una respuesta desmesurada o una «bomba»
  comprimida no llenan la memoria; nunca pisa un archivo tuyo; se propone guardarlo fuera del
  proyecto y, si lo guardas dentro, queda fuera de la publicación. Puede tachar los secretos
  que alguien pegó en un issue o en el código comentado.
- Lo que GitHub no da y por eso no está: quién puso cada reacción (solo cuántas), las versiones
  anteriores de un texto editado (solo cuándo se cambió por última vez) y lo borrado.

```
python -m gitpush_studio.cli issues-txt ana/app -o app-historial.txt --mentions --redact
```

## Qué cambia en 3.3

### Aplicar un TXT de vuelta (📥 Aplicar TXT · `apply-txt`)

Le pasas el TXT a una IA, te devuelve los archivos cambiados («MODULO: ruta» y el contenido,
con o sin ``` de Markdown, con su charla alrededor) y lo pegas aquí. Antes de tocar nada
enseña cada archivo como **nuevo**, **modificado** (con «Ver cambios»: las líneas que entran y
salen), **igual** o **no se aplica** con su motivo. Lo que garantiza, con prueba cada cosa:

- **Nunca fuera de la carpeta**: rutas absolutas, «..», `.git`, enlaces simbólicos o uniones de
  Windows en el camino (aunque apunten dentro), nombres que solo cambian en mayúsculas y
  nombres que Windows no admite se rechazan.
- **Nunca borra ni vacía**: las notas del TXT («binario omitido», «borrado», un trozo de un
  archivo partido) no son contenido y no se aplican; un cuerpo vacío no vacía un archivo.
- **Lo que no cambió no cambia**: se modifica línea a línea con un algoritmo de diferencias
  propio (Myers). Cada línea igual se copia byte a byte del original —su final de línea, sus
  espacios del final, su codificación, hasta sus bytes rotos— y solo las líneas nuevas se
  escriben, con el final de línea y la codificación del archivo (UTF-8, UTF-16, ANSI, BOM).
  Una IA que quita espacios o cambia los `\r\n` no provoca ningún cambio.
- **Copia exacta antes**: en un repositorio, una rama `respaldo-FECHA` (no se publica; se
  recupera desde «⏪ Versiones»); fuera de git, una carpeta en `~/.gitpush_studio/respaldos`.
- **Si algo cambió entre revisar y aplicar** (lo editaste, apareció un archivo, alguien puso
  un enlace), no se escribe ninguno.
- **Lo que parece un resumen de la IA** («# … resto del código igual …» en lugar de cien
  líneas) o una respuesta cortada al final se marca «⚠ revisar» y no viene marcado.
- **Los secretos tachados vuelven a ser los reales** (ver abajo): una línea con «••••••••» se
  empareja con la del original; si no corresponde a ninguna, ese archivo no se aplica.

### El TXT para una IA (📄 Consolidar a TXT · `pack`)

- **Secretos tachados** (viene marcado): cada valor que la revisión de seguridad da por
  secreto se escribe «••••••••» (`TOKEN = "••••••••"`, `postgres://ana:••••••••@host`, el cuerpo
  de una llave privada). En los archivos de claves por nombre (.env, credentials.json…) se
  tachan todos los valores, y si no tienen forma «clave=valor», el contenido entero. También
  en los archivos enormes que se copian por bloques (una llave nunca queda partida).
- **Sin lo que no aporta**: archivos de bloqueo de dependencias, minificados, generados y
  código de terceros salen como una nota «<OMITIDO PARA IA…>» con su tamaño.
- **Solo lo que cambió** desde la última publicación (el último commit): enteros (se pueden
  aplicar de vuelta) o solo sus diferencias («DIFERENCIAS: ruta», que nunca se aplican). El
  árbol sigue siendo el del proyecto completo.
- **Tokens y partes**: dice cuántos tokens ocupa más o menos y lo reparte en partes que quepan
  en el contexto de la IA (32.000 a 1.000.000 de tokens), sin partir nunca un archivo salvo
  que él solo no quepa (entonces sus trozos llevan «SIGUE EN…» / «VIENE DE…»). Las partes
  van a una carpeta «nombre-partes»; las viejas se borran solo si son nuestras.
- **📋 Copiar**: el TXT al portapapeles, o parte a parte (cada pulsación, la siguiente).
- **Más rápido en repositorios grandes**: lo que no cambió se lee de git con un solo proceso
  (en Windows, abrir miles de archivos es lento por el antivirus). El resultado es idéntico byte
  a byte: solo se usa si git garantiza que es lo mismo que hay en la carpeta.

### Seguridad

- **Nunca en el repositorio equivocado**: si la carpeta ya publica en un repositorio (su
  «origin») y el formulario dice OTRO —cargaste otro perfil, soltaste otra carpeta, la URL se
  quedó la del proyecto anterior—, antes se cambiaba el «origin» sin avisar y el proyecto se
  subía allí (en modo espejo, ese repositorio quedaba igual que la carpeta). Ahora, antes de
  escribir nada, pregunta: **publicar en el de la carpeta** (la opción destacada; el formulario
  pasa a decir ese), en el del formulario o en ninguno (cerrar = ninguno). La auto-publicación
  no pregunta: se pone en pausa. En la terminal pregunta, y con `--yes` exige además
  `--switch-remote`. «Traer cambios» avisa si vas a traer de otro repositorio, y «Crear
  versión» se niega. El mismo repositorio escrito de otra forma (https o ssh, mayúsculas,
  «.git», un token dentro) no cuenta como otro, y un token metido en la URL no se enseña nunca.
- **Cambiar de carpeta pausa la auto-publicación**: antes, la ronda siguiente pasaba a vigilar
  y publicar la carpeta nueva con la URL de la anterior. Al abrir una carpeta que ya publica en
  un repositorio, una URL vacía se rellena con la suya; una distinta se avisa. En «Publicar
  varias carpetas», el nombre propuesto es el del repositorio en el que ya publica cada una.
- **🕵 Revisar historial** (`scan-history`): busca secretos en TODOS los commits de ramas y
  etiquetas (no en los respaldos locales), cada contenido una sola vez, y dice en qué commit
  entró y si sigue en la versión actual. Y lo importante: una clave que llegó a GitHub hay que
  cambiarla en su servicio, porque borrarla no la quita del historial.
- **Más de 100 MB con Git LFS**: en la revisión, «📦 Subir con Git LFS» los pasa a LFS (una línea
  por archivo en el `.gitattributes`). Todo o nada: si alguno ya está en un commit anterior, se
  explica y no se toca nada. Lo que ya va por LFS no vuelve a avisar.
- **❓ ¿Por qué no se sube?** (`why`): la regla exacta que deja fuera un archivo — el
  `.gitignore` y su línea, el de una subcarpeta, la lista privada, tu lista global de git,
  otro repositorio dentro, una carpeta vacía…

### Comodidad y velocidad

- **Auto-publicación en tiempo real**: el sistema avisa de cada cambio (Windows y Linux, por
  ctypes) y se comprueba unos segundos después; la ronda cada X minutos queda de respaldo.
- **git más rápido**: en carpetas grandes activa `core.untrackedCache` (solo en discos donde es
  fiable) y `core.fsmonitor` (Windows y macOS), nunca si ya los configuraste tú.
- **«Ver» en la vista previa**: las líneas exactas que cambian en cada archivo.
- **Arrastrar y soltar** (Windows): una carpeta pasa a ser la del proyecto; un TXT abre
  «Aplicar TXT». **Atajos**: Ctrl+Enter publica, F5 analiza, Ctrl+S guarda el perfil, Ctrl+T
  consolida, Ctrl+R aplica un TXT, F1 la ayuda.
- **Windows**: icono en la bandeja con avisos mientras la auto-publicación vigila (al minimizar
  se guarda ahí), abrir la app al iniciar Windows vigilando la última carpeta, aviso de
  versiones nuevas (si en Opciones indicas el repositorio de la app) y un **.exe sin Python**:
  `python tools/construir_exe.py`, o el flujo de GitHub Actions que lo construye y lo adjunta a
  la release al publicar una etiqueta `v…`.

## Qué cambia en 3.2 (auditoría de seguridad de los datos)

Cada punto es un fallo **confirmado ejecutándolo**, corregido y con su prueba de regresión.

- **Publicar en agregar/editar pisaba archivos ignorados**: si GitHub tenía un `config.env` y tú
  tenías el tuyo (ignorado), el merge lo sobrescribía sin avisar y tu versión se perdía (no
  estaba en ningún commit). Ahora se aparta durante el merge, vuelve intacto y además queda
  una copia exacta.
- **El respaldo se publicaba**: era un commit sobre tu rama, y al publicar subía a GitHub lo que
  nunca pasó por la vista previa ni la revisión (borradores, un `.env` no ignorado). Ahora es
  una rama aparte, exacta e invisible para la publicación.
- **Traer cambios y restaurar perdían archivos ignorados** que la operación pisaba (git los
  trata como desechables), y la copia no era byte a byte (filtros de fin de línea, hooks).
- **Mantener un borrado en la vista previa** podía borrar un archivo tuyo que estaba donde hacía
  falta una carpeta.
- **Excluir un archivo ya publicado en modo agregar/editar** lo borraba de GitHub sin que la
  vista previa lo dijera.
- **Una etiqueta con el nombre de la rama** hacía que se combinara otra historia al publicar.
- **El TXT podía escribir FUERA del proyecto** a través de un enlace roto con su nombre (un
  repositorio descargado con `tool.txt → ~/.ssh/authorized_keys`), **copiar una clave privada
  tuya** si un archivo era un enlace a ella, **colgarse para siempre** con una tubería (FIFO),
  romperse con nombres que no son UTF-8 dejando el TXT anterior destruido, y `pack`/«Generar
  TXT» **sobrescribían un .txt tuyo**. Ahora: no se sigue ningún enlace, no se abre nada que no
  sea un archivo normal, la escritura es atómica y nunca encima de algo que no sea un TXT de la
  app.
- **El TXT incluía lo que mandaste excluir** con `/**/x`, con un `.gitignore` guardado con BOM o
  con un `.gitignore` en una subcarpeta (carpetas sin repositorio).
- **Revisión de secretos**: un ejemplo encima de la contraseña real la tapaba (y se publicaba en
  automático); una contraseña con un `$` dentro, o con «test» o «here» en medio, se tomaba por
  un valor de ejemplo (y en automático también pasaba); UTF-16 y archivos de más de 1 MB no se
  leían; faltaban formatos actuales; 300 avisos por nombre dejaban el contenido sin mirar.
  Además, muchos menos avisos falsos.
- **Configuración**: `profiles` con un tipo inesperado se vaciaba y el siguiente guardado borraba
  los perfiles para siempre; `last_profile`/`last_state` raros impedían arrancar; un BOM del Bloc
  de notas se tomaba por archivo roto. Ahora se valida, se copia el original y nunca se guarda
  encima de lo que no se pudo leer ni apartar.
- **Red y procesos**: el token se mandaba a cualquier servidor del remoto (ahora solo a
  github.com) y seguía las redirecciones de urllib a otro servidor; un git colgado sin escribir
  nada ignoraba el tiempo máximo; una respuesta que no era JSON o enorme tumbaba la operación;
  un repositorio raro tumbaba una descarga en lote; una instantánea a medias (disco lleno)
  quedaba marcada como completa; un nombre `C:algo` dentro de un .tar.gz apuntaba fuera del
  destino en Windows.
- **Actualizar un clon descargado** podía pisar archivos ignorados o mover la rama equivocada si
  estaba en otra; ahora se aparta y lo explica. Y lo comprobado al empezar se vuelve a mirar
  después de la descarga (que puede tardar minutos): si tocaste algo entre medias, no se pisa.
- **Un repositorio dentro del proyecto se borraba entero**, historial incluido, al traer cambios
  en modo espejo, al restaurar una versión, al publicar en agregar/editar o al actualizar un
  clon, si la otra versión tenía un archivo con su nombre (`git reset --hard` y `git merge` lo
  hacen sin preguntar; comprobado). Ahora se detecta antes y no se toca nada.
- **Publicar un proyecto con otro repositorio dentro** subía un enlace roto (una carpeta que no
  se abre en GitHub, sin un solo archivo) y decía «publicado». Ahora esa carpeta se queda fuera
  y se explica.
- **Instantáneas**: si una descarga en una carpeta vacía fallaba, la «limpieza» borraba todo lo
  que hubiera dentro, también lo que guardaste ahí mientras se descargaba. Ahora se extrae en
  una carpeta temporal al lado y solo se coloca si sale entera; si el destino dejó de estar
  vacío, no se toca.
- **Un cambio guardado mientras se traían cambios o se restauraba** (después de la copia de
  seguridad) se perdía. Ahora se detecta justo antes de tocar nada y se para.
- **Nombres que git lee como patrones**: un archivo llamado `:!a.txt` significa para git «todo
  menos a.txt». Mantener su borrado en la vista previa ejecutaba `checkout FETCH_HEAD --` con
  ese nombre y **pisaba todos tus archivos modificados** con la versión de GitHub; excluirlo
  dejaba de publicar el proyecto entero (y el modo espejo lo borraba de GitHub). Ahora toda
  ruta va a git como literal (`--literal-pathspecs`).
- **Un repositorio dentro del proyecto sin ningún commit** hacía fallar `git add` y no se podía
  publicar nada; ahora se deja fuera antes de añadir.
- **Analíticas**: buscar duplicados abría los enlaces del proyecto siguiéndolos; uno que
  apuntara a una tubería o a `/dev/tty` dejaba el análisis colgado sin poder detenerlo.
- **macOS**: el token iba como argumento de `security` (visible con `ps`); ahora va por stdin.
- **Auto-publicación**: un fallo inesperado en el hilo de comprobación la paraba en silencio.

## Qué cambió respecto a 1.5

- **Pipeline declarado** (`publish.STEPS`) con contexto propio por publicación → `publish_many`.
- **Git como fuente de verdad**: revisión con `git ls-files --cached --others --exclude-standard`
  (respeta .gitignore anidados y lo ya rastreado); `.gitignore` se escribe antes de revisar;
  auto-publicación con `git status --porcelain` (huella MD5 solo antes del primer `git init`).
- **Config**: un `profiles.json` ilegible se aparta como `.bak-FECHA` y se avisa; guardado atómico.
- **Token**: nunca en argv ni en `.git/config` (`GIT_CONFIG_*` por entorno, git ≥ 2.31);
  fuera de Windows va al llavero del sistema; si no hay, la app lo dice en vez de decir «cifrado».
- **Actualizar en vez de volver a bajar**: al repetir la descarga de un perfil, «Si ya está
  descargado: Actualizar» trae solo lo que cambió. En un clon, `fetch` (con `--depth 1` si la
  copia era ligera, para que siga siéndolo) y avance rápido; en una instantánea, un `ls-remote`
  compara el sha con el guardado en `.gitpush-instantanea.json` y, si no cambió, **no se descarga
  nada**. Nunca se pisa trabajo del usuario: una carpeta con cambios sin guardar o con commits
  propios se deja como está y se explica por qué, y al actualizar una instantánea la anterior se
  aparta como `repo.anterior-FECHA` en vez de borrarse.
- **Listado por GraphQL**: con token, los repositorios de un perfil se piden con una sola consulta
  (100 por página, campos exactos y el login del dueño incluido), en vez de `/user` + N páginas
  REST. GraphQL exige autenticación, así que sin token se usa REST; y si GraphQL falla por lo que
  sea, se vuelve a REST sin molestar al usuario. La consola dice por qué vía fue y cuántas
  peticiones costó.
- **Dos formas de bajar un perfil**: *Clonar (con git)*, la de siempre, deja repositorios
  completos desde los que se puede publicar, traer cambios y ver versiones; *Instantánea
  (.tar.gz)* baja el comprimido de cada repositorio y extrae solo los archivos, mucho más rápido
  y ligero (una petición HTTP, sin packfile y sin crear `.git`), pero esas carpetas no son
  repositorios. La primera puerta es `codeload.github.com`, que no consume peticiones de la API;
  si falla, se intenta el endpoint documentado `/repos/{owner}/{repo}/tarball/{ref}`, que sí las
  consume pero funciona con repositorios privados. La extracción rechaza rutas absolutas, `..`,
  enlaces y cualquier miembro que se salga de la carpeta de destino.
- **Clonación masiva**: «Detener» mata los clones en curso y limpia carpetas a medias. Un fallo
  pasajero (corte de red, servidor ocupado, `429`) se reintenta hasta dos veces con espera
  creciente, y un «baja el ritmo» de GitHub pausa **toda la cola** 20 s en vez de que los demás
  sigan insistiendo; «Detener» interrumpe esa pausa al instante. Los fallos que no se arreglan
  insistiendo (token inválido, repositorio inexistente) fallan a la primera.
- **Nombres que parecían patrones**: al excluir un archivo concreto (vista previa, revisión o
  el TXT del proyecto) su nombre se escribe escapado, como hace git. Sin escapar,
  `datos[2024].csv` se leía como «uno de estos caracteres», no coincidía con el archivo y
  **se subía igualmente**; ahora el patrón es `/datos\[2024\].csv` y excluye ese archivo y
  solo ese. Se escapan también la barra invertida y el espacio final, y la ruta ya no se
  recorta: `informe final .txt` apuntaba a `informe final`, es decir a otro archivo. Lo que
  escribes tú en el cuadro de ignorar no se toca —ahí `*.log` sigue siendo un comodín—, pero
  si escribes el nombre literal de un archivo que existe y lleva comodines, la consola te lo
  dice y te enseña cómo escribirlo escapado, en vez de no hacer nada en silencio.
- **El cuadro de ignorar habla el idioma de git**: `**/`, `*` y `?` que no cruzan la barra,
  clases `[Dd]`, `[!x]` y escapes se interpretan con las reglas de git, no con las de
  `fnmatch`. Antes `**/.env` se escribía en el `.gitignore` (git lo respetaba) pero el
  comparador propio no lo entendía, así que un `.env` **ya publicado no se desrastreaba** y
  seguía en GitHub, y además **entraba en el TXT**, que es el archivo donde más duele. Para
  decidir qué deja de subirse se pregunta directamente a git
  (`ls-files --cached --ignored --exclude-from`), y `tests/test_ignore_vs_git.py` compara
  archivo por archivo, contra `git check-ignore` real, lo que dicen los dos.
- **El TXT no pisa nada tuyo**: el nombre por defecto es el de la carpeta, así que un
  proyecto «notas» con su propio `notas.txt` lo habría perdido —`open(…, "wb")` no pregunta—
  y encima el `.gitignore` lo habría sacado de GitHub: las dos copias de un clic. Ahora se
  comprueba antes; si el archivo no lo generó la aplicación (se reconoce por su cabecera), el
  TXT se guarda como `notas-unificado.txt` y se avisa. Rehacer un TXT propio sí lo
  sobrescribe, que es lo que se quiere. El destino se resuelve una sola vez siguiendo los
  enlaces simbólicos: un atajo que apuntara dentro del proyecto dejaba el TXT ahí sin
  excluirlo, y se subía.
- **Publicar nunca destruye otra rama local**: «la carpeta manda» renombra la rama actual al
  destino con `branch -M`, que es `--force`. Si ya existía una rama local con ese nombre y sus
  propios commits, desaparecía y solo quedaba en el reflog. Ahora se aparta primero como
  `main-apartada-FECHA` y se avisa.
- **Archivos con nombres que no son UTF-8**: git los sube, pero la revisión de seguridad no
  puede leerlos y el TXT no puede incluirlos. Antes se descartaban en silencio y la revisión
  decía «✔ sin hallazgos»; ahora la consola dice cuántos hay y sugiere renombrarlos.
- `LC_ALL=C` en git: los mensajes se reconocen en cualquier idioma.
- Doce diálogos sobre dos clases base; un solo camino de publicación para la individual,
  la múltiple y la automática.
