# Guía detallada

Cómo funciona GitPush Studio por dentro: qué garantiza cada operación y por qué. Para empezar
a usarla, el [README](../README.md); lo que cambió en cada versión, el [historial de cambios](../CHANGELOG.md).

- [Ejecutar y comprobar](#ejecutar-y-comprobar)
- [Flujo local ↔ GitHub](#flujo-local--github)
- [Revisión de seguridad](#revisión-de-seguridad)
- [Analizar proyecto (📊)](#analizar-proyecto-)
- [Registro de diagnóstico (🩺)](#registro-de-diagnóstico-)
- [Torre de control (🗼)](#torre-de-control-)
- [Publicación múltiple](#publicación-múltiple)
- [Lo que no se publica, sin .gitignore](#lo-que-no-se-publica-sin-gitignore)
- [El programa sin Python](#el-programa-sin-python)
- [Listas largas](#listas-largas)
- [Cómo se sabe que las pruebas sirven (pruebas de mutación)](#cómo-se-sabe-que-las-pruebas-sirven-pruebas-de-mutación)
- [Mapa del código](#mapa-del-código)

## Ejecutar y comprobar

Desde la carpeta del proyecto (la que tiene `GitPushStudio.pyw` y la carpeta `gitpush_studio/`):

```
pip install customtkinter          # solo para la interfaz gráfica
python tools/construir_exe.py      # el programa sin Python de este sistema, en dist/ (también
                                   # con doble clic; si falta PyInstaller, se ofrece a instalarlo)
python tools/construir_exe.py --paquete   # …y el archivo que se adjunta a la versión
python -m gitpush_studio           # interfaz
python -m unittest discover -s tests -t . -v
python -m unittest tests.test_safety tests.test_backups -v     # seguridad de datos
python tools/estatico.py                   # revisión estática, sin instalar nada (segundos)
python tools/cobertura.py --zonas          # la suite, y que ejecuta ENTERO lo que borra y pisa
python tools/mutaciones.py                 # ¿las pruebas detectan los fallos? (el lote a mano)
python tools/mutaciones_auto.py --diario d.jsonl   # …y todas las roturas automáticas (más de
                                           # una hora; se puede cortar y seguir con la misma orden)
python tools/mutaciones_auto.py --diario d.jsonl --tope 0   # las que sobrevivan, con TODAS las pruebas
python tools/mutaciones_auto.py --revisar-aceptadas         # ¿las aceptadas siguen dando igual?
python tools/benchmark.py --files 20000                         # rendimiento

python -m gitpush_studio.cli publish --profile web --profile api --profile docs
python -m gitpush_studio.cli publish --folder ./mi-app --url https://github.com/yo/mi-app.git --yes
python -m gitpush_studio.cli publish --folder ./mi-app --url https://github.com/yo/nuevo.git --yes --switch-remote
python -m gitpush_studio.cli batch --project ./web --project ./api --project "./docs=mis-docs"
python -m gitpush_studio.cli scan ./mi-app
python -m gitpush_studio.cli pack ./mi-app -o mi-app.txt      # nunca encima de un .txt tuyo
python -m gitpush_studio.cli pack ./mi-app --for-ai --redact --changes archivos --split-tokens 128000
python -m gitpush_studio.cli apply-txt ./mi-app respuesta-de-la-ia.txt --diff   # pregunta antes
python -m gitpush_studio.cli apply-zip ./mi-app Descargas/mi-app_2.0.zip --dry-run --diff
python -m gitpush_studio.cli apply-zip ./mi-app Descargas/mi-app_2.0.zip --delete viejo.js
python -m gitpush_studio.cli scan-history ./mi-app             # secretos en todo el historial
python -m gitpush_studio.cli issues-txt yo/mi-app -o historial.txt --redact   # issues y PR
python -m gitpush_studio.cli issues-txt yo/mi-app --workers 8 --no-graphql      # a tu manera
python -m gitpush_studio.cli why ./mi-app notas/borrador.md    # ¿por qué no se sube?
python -m gitpush_studio.cli analyze ./mi-app --html informe.html --json datos.json
python -m gitpush_studio.cli pull ./mi-app --url https://github.com/yo/mi-app.git --mode merge
python -m gitpush_studio.cli versions ./mi-app
python -m gitpush_studio.cli tower                                      # todos tus proyectos
python -m gitpush_studio.cli tower --offline                            # …sin preguntar a GitHub
python -m gitpush_studio.cli restore ./mi-app 272f003                    # versión: commit nuevo
python -m gitpush_studio.cli restore ./mi-app respaldo-2026-10-16-0930   # respaldo: sin commit
python -m gitpush_studio.cli release ./mi-app --url https://github.com/yo/mi-app.git --token ghp_… --tag v1.2.0
```

## Flujo local ↔ GitHub

- **Copias de seguridad exactas que no se publican.** Antes de cualquier operación que pise
  o borre archivos (traer cambios, restaurar, recuperar un respaldo, y al publicar si un
  archivo tuyo ignorado choca con uno de GitHub) se guarda la carpeta en una rama
  «respaldo-FECHA» **byte a byte** (`hash-object --no-filters`: con CRLF, binarios, nombres que
  no son UTF-8), con un índice temporal (el tuyo no se toca), sin hooks y sin mover tu rama.
  Entran lo rastreado, lo no rastreado y —aunque estén ignorados— los archivos que la operación
  va a pisar. Esa rama **no forma parte de lo que se publica**.
- **Nada se borra «porque está en la copia»**: antes de borrar un archivo se recalcula, con una
  implementación propia del identificador de git (`gitobj`), que lo que hay en el disco es lo
  guardado. Si cambió entre medias, no se borra.
- **Traer cambios de GitHub** (⬇⬆): «Comprobar» enseña qué pasaría **en cada modo** (al cambiar
  de modo se vuelve a pintar) y al aplicar se trae **exactamente lo que se enseñó**: si GitHub
  cambió entre medias, no se aplica nada y se pide comprobar otra vez.
  - *Combinar*: lo tuyo sin publicar **se queda sin commit** (al publicar pasará por la vista
    previa y la revisión de secretos). Si GitHub y tú cambiasteis el mismo archivo se juntan
    las líneas y, donde chocan, gana GitHub; un binario, entero. Si un lado borró lo que el
    otro cambió no se adivina: no se toca nada y se propone el modo espejo.
  - *Espejo de GitHub*: la carpeta queda exactamente como GitHub; lo ignorado que no estorba
    se queda.
- **Versiones** (⏪): «Restaurar» una versión prepara el commit nuevo ANTES de tocar nada (si git
  no puede crearlo —identidad, firma—, la carpeta sigue intacta). «Recuperar» un **respaldo**
  devuelve sus archivos a la carpeta **sin commit**: un respaldo puede contener un `.env` o un
  borrador que nunca se publicó, y restaurarlo como versión lo habría metido en el historial.
- Nunca se trabaja encima de una operación de git a medias (merge, rebase, cherry-pick,
  bisect), de conflictos sin resolver ni de un HEAD suelto: se explica y no se toca.
- **Si la carpeta cambia mientras se trabaja** (un editor que guarda, una sincronización), lo
  que la operación iba a pisar ya no coincide con la copia: justo antes de tocar el primer
  archivo se comprueba (estado en git + tamaño, fecha y tipo de cada ruta afectada) y, si algo
  cambió, no se hace nada. Lo que la operación no toca no se vigila: guardar otro archivo no
  bloquea nada.
- **Otros repositorios dentro del proyecto** (una carpeta con su propio `.git`): si la versión
  que llega pone un archivo en su sitio, git borraría la carpeta entera con su historial, y eso
  no cabe en un respaldo. Se detecta antes y no se empieza (espejo, restaurar, publicar en
  agregar/editar, actualizar un clon); en *Combinar* aparece como un choque más. Al publicar,
  esa carpeta **no se sube** (git solo guardaría un enlace a un commit que GitHub no tiene) y
  se explica por qué; un submódulo registrado en `.gitmodules` se publica como siempre.
- **Ramas** (🌿): la carpeta manda; los nombres se validan con las reglas de git antes de llegar
  a la línea de comandos (un «-» delante sería una opción de git), y siempre se usa el nombre
  completo `refs/heads/…` (con `fetch origin main` a secas, una **etiqueta** llamada `main` en
  GitHub ganaba a la rama y se combinaba otra historia).
- **Vista previa archivo por archivo**: *Mantener* un borrado lo devuelve desde GitHub sin pisar
  nada de la carpeta (tampoco un archivo que esté donde hace falta una carpeta); *No subir* un
  nuevo lo saca del índice; *No actualizar* un modificado deja tu archivo como está. En modo
  agregar/editar la vista previa también anuncia lo que desaparecerá de GitHub porque lo
  excluiste tú (cuadro de ignorar o revisión), y se puede mantener.
- **Licencia al publicar**: `LICENSE` solo si el proyecto no tiene ninguna; se reconocen
  `LICENSE*`, `LICENCE*`, `COPYING*`, `UNLICENSE`, `COPYRIGHT` y la carpeta `LICENSES/`, y la
  creación es exclusiva (si aparece una entre medias, no se pisa).
- **Revisión de seguridad con nivel de confianza** (`alta` / `media` / `baja`): ver más abajo.
- **Conectarse con el token guardado**: la autorización viaja por entorno (`GIT_CONFIG_*`, nunca
  en argv ni en `.git/config`) y **solo hacia `https://github.com/`**: un remoto que apunte a
  otro servidor no la recibe nunca. En la API, una redirección a otro servidor no lleva la
  cabecera `Authorization`.
- **Publicar versión** (🏷): se comprueba antes que la etiqueta no exista ya en GitHub (creada
  desde la web u otro equipo) y que no se llame igual que una rama.
- **SHA-1 y SHA-256** (desde la 3.9.7). Git nombra cada commit con SHA-1 (40 caracteres) o,
  en los repositorios nuevos, con SHA-256 (64); el formato se elige al crear el repositorio y
  git no puede traer ni subir commits entre dos de formatos distintos. GitHub deja elegir
  SHA-256 desde diciembre de 2026 (por defecto sigue siendo SHA-1), y Git 3 lo hará el
  formato por defecto de los repositorios locales. Al publicar, en «Preparando el repositorio
  local…» y antes de escribir nada, se pregunta a GitHub su formato (`objectformat`):
  `git ls-remote` con la traza del protocolo encendida (si GitHub tiene commits, lo dice el
  largo de sus identificadores; si está vacío, la capacidad `object-format` que anuncia; solo
  cuenta lo que manda el servidor, no lo que repite el cliente). Una carpeta que aún no es
  repositorio nace con el formato de GitHub. Si la carpeta ya tiene otro, se explica y se
  pregunta (en la terminal, s/N; con `--yes`, sí); la publicación automática nunca convierte.
- **Convertir el repositorio de la carpeta** (`convertformat`): ningún archivo de la carpeta se
  lee ni se toca. `git fast-export | git fast-import` pasa el historial entero a un repositorio
  nuevo dentro de `.git` (mismos autores, fechas y mensajes; se quitan las firmas, hechas sobre
  los identificadores viejos). Las copias de lo que hay en GitHub (`refs/remotes`,
  `refs/prefetch`) no se convierten: la publicación las vuelve a traer, y quedan en el
  respaldo. ANTES de cambiar nada se comprueba: las mismas ramas y etiquetas, cada una del
  mismo tipo y apuntando a lo mismo (fechas y asunto del commit, o la etiqueta y lo que
  etiqueta); el mismo número de commits en total y en cada rama; y en el último commit,
  archivo por archivo, la misma ruta, el mismo modo y el mismo contenido (el SHA-1 de cada
  archivo, calculado también en el lado SHA-256), además de autores, fechas y mensaje
  completo. Después se
  cambian las piezas (objetos, referencias, índice) apuntando cada paso en un diario ANTES de
  darlo, con rutas relativas a `.git`: si algo falla se deshace todo, y si el programa se
  cierra a mitad, la siguiente publicación (o «Traer cambios») lo deshace; deshacer también se
  apunta paso a paso, así que nada se deshace dos veces. El índice se rehace desde el último
  commit con sus marcas «assume unchanged» y «skip worktree» (sin ellas, la publicación
  subiría lo que pediste no mirar), y la lista de «git stash» se rehace con sus mensajes. El
  repositorio anterior queda entero en `.git/gitpush-respaldo-<formato>-FECHA`, con un
  `LEEME.txt` que dice cómo clonarlo. Un cerrojo del sistema impide que dos publicaciones
  conviertan la misma carpeta a la vez. Si algo falla antes de cambiar ninguna pieza, el
  mensaje lo dice siempre («No he tocado nada») y, si fue una orden de git, cuál; y una
  pregunta a git que no se contesta (¿hay notas?, ¿qué marcas tiene el índice?) para la
  conversión en vez de tomarse por un «no». No se convierte —y se explica sin tocar nada— con
  submódulos en la historia, notas de git, sustituciones (`git replace`, injertos), worktrees
  enlazados, una copia superficial o parcial, sparse checkout, ramas en reftable, archivos de
  Git LFS sin Git LFS instalado, una operación de git a medias u otro programa de git
  trabajando; siempre se ofrece la otra salida (otro repositorio en GitHub con el formato de
  la carpeta).
- **Solo «esa rama no existe» es una primera publicación.** Si `git fetch` de la rama falla por
  cualquier otra cosa (formatos distintos, credenciales, red, un repositorio que no existe),
  la publicación se para antes del commit y dice por qué. Hasta la 3.9.6 seguía como si
  GitHub estuviera vacío, y el push rechazado se explicaba como «alguien más subió algo
  mientras publicabas». Ese mensaje sale ahora solo cuando git dice eso de verdad («fetch
  first», «non-fast-forward»); un «[remote rejected]» se explica como la regla que es (rama
  protegida, correo privado, protección de secretos u otra regla del repositorio).

## Revisión de seguridad

Se lee el **contenido de todos los archivos de texto** que se publicarían: los de hasta 1 MB en
paralelo y los grandes (hasta 64 MB) por trozos solapados con memoria acotada; los textos en
**UTF-16** (lo que escribe PowerShell) se leen como texto. Cada regla revisa **todas** sus
coincidencias (un valor de ejemplo encima ya no tapa la contraseña de verdad de debajo) y la
lista se recorta al final quedándose con lo más grave, nunca antes de mirar el contenido.

- **Formatos de proveedor** (`alta`): llaves privadas (PEM, OpenSSH, PGP, PuTTY), GitHub
  (`ghp_ gho_ ghu_ ghs_ ghr_ github_pat_`), GitLab, AWS (id y clave secreta), Google (API y
  OAuth), Slack (tokens y webhooks), Stripe, OpenAI y otros servicios de IA (`sk-…`), SendGrid,
  npm, PyPI, Hugging Face, Telegram, Discord, Azure Storage y contraseñas en cadenas de conexión
  (`postgres://u:clave@…`). Un relleno evidente (`ghp_xxxx…`, `AKIAIOSFODNN7EXAMPLE`, `…`)
  baja a `baja`.
- **Asignaciones** (`API_KEY = "…"`, `DB_PASSWORD=…` en `.env`/`.properties`/`.tfvars`/YAML,
  `define('DB_PASSWORD', …)`): `media`; `alta` si el valor es largo y aleatorio; `baja` si
  parece un ejemplo, una etiqueta («Contraseña» en un archivo de traducciones) o una frase. En
  código fuente, `password = getpass()` es una expresión y no se marca.
- **Nombres** (`alta`): `.env*`, `.envrc`, `id_rsa*`, `*.p12`, `*.pfx`, `*.jks`, `*.ppk`,
  `.git-credentials`, `.netrc`, `*.tfstate`… Los `.pem` y `.key` **se miran por dentro**: un
  `cacert.pem` con certificados públicos o una presentación `charla.key` ya no se marcan.
- Lo que no se pudo leer (un texto descomunal, el presupuesto agotado) **se dice** en vez de dar
  un «sin hallazgos» falso. La ventana marca por defecto lo que no es `baja`, y la
  auto-publicación solo se detiene por `alta` o `media`.
- En la ventana, los avisos van por grupos (archivos grandes, posibles secretos). Cada grupo
  dice cuántos tiene marcados y, si tiene más de uno, lleva **«Marcar todos» y «Desmarcar
  todos»**: solo tocan las casillas de ese grupo, y el que ahora no haría nada se ve apagado.
- Por eso **«parece un valor de ejemplo»** (`baja`) solo se dice cuando lo es: plantillas
  (`${VAR}`, `$VAR`, `{{ var }}`, `<tu-token>`), señales claras (`example`, `changeme`,
  `dummy`, `xxxx`) o un valor hecho ENTERO de palabras de relleno (`your_api_key_here`,
  `test123`, `tu_clave_aqui`). Un `$` dentro de una contraseña (`Xk9#mQ2$vL7p`) o una palabra
  como «test» en medio (`Contest2024!`) ya no la rebajan.

Rendimiento (`tools/benchmark.py`, 20.000 archivos, 62 MB, la misma máquina antes → ahora):
recorrido 0,1 s, revisión de secretos 4,3 → 2,6 s, TXT 1,9 → 0,52 s, analíticas 6,4 → 5,1 s,
copia exacta 0,8 s. La revisión y las analíticas se benefician de la misma lectura exacta.

## Analizar proyecto (📊)

Lenguajes y líneas (código, comentario, en blanco; 59 lenguajes, con docstrings), cuánto es
tuyo y cuánto generado o de terceros, archivos duplicados, los más grandes y los TODO; y si es
un repositorio, el historial leído en flujo: quién ha trabajado (uniendo los alias de una misma
persona), cuándo (por meses y por día y hora, en la zona horaria del autor) y qué archivos se
tocan más (siguiendo los renombrados). Se guarda como **informe HTML autónomo** (gráficos
propios, tema claro/oscuro, tablas accesibles, sin ninguna conexión: política CSP
`default-src 'none'`) o como JSON.

## Registro de diagnóstico (🩺)

Lo que pasa por la consola se guarda también en `~/.gitpush_studio/registro/` (5 archivos de
1 MB como mucho, rotando solos) para poder entender un fallo después de cerrar la app. Antes de
escribir se tapan los tokens y las contraseñas dentro de URLs.

## Torre de control (🗼)

Todos los proyectos en una sola pantalla. Salen los perfiles guardados (por orden alfabético,
como en la barra lateral) y, detrás, las carpetas de «Publicar varias carpetas» que no tienen
perfil; una carpeta escrita de dos maneras es el mismo proyecto y sale una sola vez. De cada
uno se miran cinco cosas, cada una por su lado y en paralelo (seis a la vez, y como mucho dos
revisiones de secretos, que son lo que más lee del disco):

| Columna | Qué mira | Cómo |
|---|---|---|
| **Sin subir** | Archivos cambiados, nuevos o borrados que aún no están en GitHub | `git status`, sin lo que el cuadro de ignorar del perfil deja fuera ni los repositorios anidados (que no se suben). «Nunca publicada» si la carpeta aún no es un repositorio; «Operación a medias» si hay un merge o un rebase sin terminar |
| **GitHub** | Si GitHub tiene commits que tu carpeta no tiene («Va por delante»), al revés («N commits por subir»), las dos cosas («Separados») o si la rama aún no existe allí | `git ls-remote` de la rama y, si ese commit ya está en tu carpeta, `rev-list --left-right --count` |
| **Web** | Si el repositorio publica una web con GitHub Pages y si esa web responde | La API (`has_pages`, la dirección y si la última publicación falló) y una petición a la web, con 10 s de tope |
| **Pruebas** | Cómo acabó lo último de GitHub Actions en la rama | La ejecución más reciente de cada flujo: si alguna falló, la primera que falló (con su enlace); si alguna sigue en marcha, «En marcha…» |
| **Secretos** | Lo que la revisión de seguridad marcaría al publicar | La misma revisión que al publicar, con el cuadro de ignorar del perfil. Lo que solo parece un ejemplo no cuenta |

Arriba, el resumen cuenta proyectos, no celdas («4 proyectos · 3 con cambios sin subir · 1 con
GitHub por delante…» o «todo al día»). Pulsar una celda explica abajo qué pasa y qué hacer, con
el enlace para verlo en el navegador; «Abrir» carga el proyecto en el formulario (su perfil o,
si no tiene, su carpeta, su repositorio y su rama, sin tocar el resto). En la terminal,
`python -m gitpush_studio.cli tower` imprime lo mismo y sale con 0 si todo está al día, con 1
si algo merece atención y con 2 si no hay proyectos; con `--offline` no consulta GitHub.

**Solo mira, no cambia nada**, y está probado con una foto completa (contenido, fecha y permisos
de cada archivo) de la carpeta, de su `.git` y del remoto antes y después:

- **Ni en tu carpeta ni en su `.git`.** Un `git status` normal reescribe el índice cuando lo ve
  desactualizado (basta con que un archivo cambie de fecha); aquí va con `--no-optional-locks`,
  que no escribe nada. GitHub se consulta con `ls-remote`, que no trae nada, en vez de `fetch`.
- **Ni en GitHub**: solo peticiones GET, sin reintentos (lo que no contesta, se vuelve a mirar con
  «Actualizar»).
- **Sin ventanas de credenciales**: `ls-remote` va con `GCM_INTERACTIVE=never` (el administrador
  de credenciales de Git para Windows no se abre) y sin preguntar en la terminal. El token
  guardado solo viaja si el perfil se conecta con él, y solo hacia github.com.
- Lo que no se puede saber se dice («Sin acceso», «Sin conexión», «No se pudo mirar») y nunca se
  toma por «al día». Una carpeta que aún no es un repositorio no pregunta nada a GitHub.
- Sin token, GitHub da 60 consultas por hora: cada proyecto de GitHub usa dos o tres por pasada.
  Con el token guardado son 5.000.

## Publicación múltiple

Hay dos caminos, y los dos terminan en el mismo motor (`publish_many`): los proyectos con
remotos distintos van en paralelo, los que comparten remoto en serie, una misma carpeta
nunca se publica dos veces a la vez, y cada proyecto recorre el pipeline completo con su
propia lista de lo que no se publica, su revisión de seguridad y su vista previa. Cuando
dos necesitan tu
decisión, las ventanas se muestran de una en una mientras los demás siguen avanzando. El
panel «Cola de publicación» enseña una fila por proyecto y permite detener (lo que ya está
en marcha termina; no se empieza nada nuevo).

**Desde los perfiles guardados.** Cada perfil describe un proyecto completo (carpeta, URL,
rama, modo, ignorar, identidad). Marca en la barra lateral los que quieras y pulsa
«🚀🚀 Publicar seleccionados».

**Varias carpetas sueltas** («🚀🚀 Publicar varias carpetas…»), para subir proyectos que no
tienes guardados como perfil sin rellenar el formulario una vez por cada uno:

- Una fila por proyecto: carpeta, nombre del repositorio (se propone a partir de la carpeta,
  con las tildes y la ñ resueltas: «Cálculo Numérico» → `Calculo-Numerico`) y la casilla
  **«📄 unir en un .txt», marcada por defecto**. «📂 Añadir las subcarpetas de…» añade de
  golpe todas las de una carpeta madre, saltando las ocultas y las de herramientas.
- **Cada fila tiene su casilla de publicar** (junto a su número) y «Publicar todos» las marca o
  desmarca a la vez. Solo se publican las marcadas; una desmarcada **se queda en la lista con
  sus datos** (y se ve apagada) para otra vez: no se comprueba, no se crea su repositorio en
  GitHub, no se genera su TXT y no estorba a las demás aunque esté a medio rellenar. El botón
  dice cuántas se van a publicar, y qué está marcado se guarda con la lista.
- Todo a **una misma cuenta**: con tu token se detecta el usuario y se crean en GitHub los
  repositorios que falten (privados por defecto); los que ya existan se reutilizan sin tocar
  su contenido. Sin token basta tu nombre de usuario, y se publica en repositorios ya
  creados.
- Rama, modo, licencia, mensaje y lo que se ignora se toman del formulario principal y se
  aplican a todos; la rama y el modo se pueden cambiar ahí mismo.
- Se comprueba **todo antes de tocar nada**: carpetas que no existen, nombres que GitHub no
  acepta, la misma carpeta dos veces, una carpeta dentro de otra del mismo lote (git rechaza
  un repositorio dentro de otro, y el de fuera acabaría con un enlace roto o con los archivos
  del de dentro) y —sobre todo— dos proyectos apuntando al mismo repositorio, que es la forma
  de que uno se coma al otro. Al final se revisa cada trabajo con las mismas reglas que una
  publicación suelta. Si algo falla, no se publica ni un proyecto: un lote a medias es peor
  que ninguno.
- **Nada se da por publicado si no arrancó**: la ventana solo se cierra cuando la publicación
  empieza de verdad. Si dices «no» al aviso del push forzado, o algo más está publicando, la
  lista sigue ahí y la consola dice por qué. Mientras se preparan los repositorios la lista se
  queda quieta (lo que se publica es lo que se ve), cada repositorio creado se anota en la
  consola en el momento —así consta aunque cierres la ventana— y un reintento tras corregir un
  nombre nunca reutiliza la URL del intento anterior.
- La lista se guarda al cerrar, así que volver a abrir no obliga a escribirlo todo otra vez.

### El TXT de cada proyecto

La casilla «unir en un .txt» es un paso más del pipeline (`step_consolidate`), con la misma
función que la herramienta «📄 Consolidar a TXT»: el árbol del proyecto y el contenido de
sus archivos en un solo archivo de texto, dentro de la propia carpeta y llamado como ella.
En la herramienta, «📂 Abrir ubicación» abre la carpeta donde quedó el TXT con el archivo ya
seleccionado (como «Abrir ubicación del archivo» del Explorador de Windows).

Va **después** de la licencia (para que el `LICENSE` recién creado también salga) y **antes**
del paso que deja fuera lo que no se publica, porque el TXT **nunca se sube**: su ruta (y la
de su temporal) entra en la lista privada de git —de modo que ni un TXT a medio escribir
llega a GitHub—, así que sigue excluido en las publicaciones siguientes y aunque se hubiera
subido antes por error (entonces se le quita el seguimiento y **sigue en tu carpeta**). No se
escribe en el `.gitignore`. Respeta el cuadro de ignorar: lo que dejaste fuera no se copia
dentro del TXT.
Si generarlo falla, se avisa y la publicación continúa: el TXT es un extra, no el objetivo.

El TXT lleva **todo tu código junto en un archivo**: guárdalo como guardarías el proyecto.

### El TXT sin límites

Antes, un archivo de más de 2 MB se quedaba fuera («omitido por tamaño») y el TXT se cortaba
a los 100 MB (200 MB el de un perfil). Ya no hay ningún tope:

- **Cada archivo de texto entra entero**, mida lo que mida. Los grandes se copian por bloques
  de 1 MB, así que la memoria no depende de su tamaño (un registro de 40 MB se vuelca con
  menos de 16 MB de memoria; las pruebas lo miden). Procesar por bloques da exactamente lo
  mismo, byte a byte, que procesar el archivo entero: las pruebas lo comprueban con bloques
  de un solo byte que parten los caracteres por la mitad.
- **Es texto si se puede leer**: el UTF-8 se copia tal cual; el UTF-16 (PowerShell, regedit) y
  la codificación clásica de Windows (ANSI: cp1252 en español, o la que use tu Windows; la de
  los CSV de Excel y los .txt antiguos) se convierten a UTF-8, así que «año» sigue siendo «año»
  (antes salía «a�o»); un byte suelto roto dentro de un UTF-8 se ve como «�». Qué es cada
  cosa lo decide el contenido (el primer byte que no es UTF-8, y si antes hubo caracteres
  UTF-8 de varios bytes), nunca dónde caen los bloques. Los binarios (imágenes, ejecutables, modelos…) se mencionan con
  su tamaño, y basta leer su principio para saberlo: uno de varios GB sin extensión conocida
  no se lee entero.
- **Un archivo que crece mientras se lee** (un registro en uso) se copia tal como era al
  abrirlo, con una nota: la copia no se alarga sin fin.
- **Progreso y «Detener»**: la herramienta muestra cuántos archivos y megas lleva; detener (o
  cerrar la ventana) no guarda nada y el TXT anterior queda como estaba. Al publicar,
  «Detener» también para el TXT, y la consola va diciendo cuánto lleva escrito.
- **El disco no se llena**: si el espacio libre baja de 512 MB (o del 5 % de un disco pequeño)
  se detiene sin guardar y lo explica; si el sistema avisa de disco lleno, lo mismo.
- **Las notas de error no llevan tu ruta**: «ERROR AL LEER ARCHIVO: Permission denied», sin
  `C:\Users\…`, porque el TXT se comparte.

Y es varias veces más rápido:

- Cada archivo se lee con **una sola lectura del tamaño exacto**. Antes se pedía «hasta 2 MB»
  y Python reservaba 2 MB por archivo aunque midiera 200 bytes: solo eso costaba cinco veces
  más que leerlo.
- **Cuántos hilos leen a la vez se mide**, no se adivina: con los archivos en la caché del
  sistema abrir uno cuesta ~5 µs y varios hilos solo se estorban (medido: el doble de lento),
  así que lee uno; en Windows, donde el antivirus revisa cada archivo antes de dejarlo abrir
  (milisegundos), se leen hasta 16 a la vez. Se vuelve a medir cada 5 segundos.
- El TXT se escribe con un búfer de 1 MB y el UTF-8 se copia sin decodificar ni recodificar;
  el listado de git consulta los tamaños con el mismo ritmo medido.

Medido en la misma máquina (Linux, 2 núcleos), versión anterior → esta:

| Proyecto | Antes | Ahora |
|---|---|---|
| 18.722 archivos, 50 MB de TXT (archivos en caché) | 2,0 s | 0,48 s |
| el mismo, listado por git | 1,96 s | 0,55 s |
| 4.000 archivos con un «antivirus» que tarda 1 ms en dejar abrir cada uno | 3,1 s | 0,5 s |
| 2 registros de 60 MB, un UTF-8 de 30 MB, un CSV ANSI, un UTF-16 y 20 binarios de 4 MB | 0,2 MB de TXT (todo «omitido por tamaño») | 169 MB completos en 0,25 s |

Los binarios no frenan: viajan dentro de los lotes sin partirlos, no se abren si su extensión
ya lo dice, y una ráfaga de miles de ellos no se acumula en memoria.

## Lo que no se publica, sin .gitignore

Antes, cada línea del cuadro «Archivos y carpetas a ignorar» se añadía al `.gitignore` del
proyecto, y el `.gitignore` se publica: en GitHub se leía `ArchivoEjemplo1.md`,
`ArchivoEjemplo2.md`, `notas/`… justo los nombres de lo que no querías enseñar. Ahora:

- **Van a la lista privada de git** (`.git/info/exclude`, módulo `exclude.py`). Git la aplica
  igual que un `.gitignore` —al añadir, en el estado, en lo que lista para la revisión y el
  TXT, en la auto-publicación—, pero vive dentro de la carpeta `.git`, que nunca se sube. En
  GitHub no queda ni el archivo ni su nombre, en ningún commit (las pruebas recorren el
  historial entero buscándolos). Lo mismo con lo que excluyen la revisión de seguridad
  («Ignorar marcados») y la vista previa («no volver a preguntar»), y con el TXT del proyecto.
- **Tu `.gitignore` no se toca**: queda byte a byte como lo dejaste. Si una línea del cuadro
  ya estaba en él (lo hacían las versiones anteriores), se quita de ahí en la siguiente
  publicación —y con ella desaparece de GitHub—; lo que escribiste tú y no está en el cuadro,
  se queda. Si al final no le queda nada, se queda vacío, no se borra. (Los commits antiguos
  de GitHub conservan los `.gitignore` de entonces: eso no se reescribe.)
- **Lo que estaba fuera sigue fuera.** La lista solo crece: publicar con el cuadro vacío,
  abrir la carpeta sin su perfil o publicar varios proyectos con el cuadro de otro no vuelve
  a subir nada. Al elegir un proyecto, el cuadro enseña todo lo que ese proyecto ya deja
  fuera; si quitas una línea y publicas, primero se pregunta («Lo que dejaban fuera volverá a
  publicarse… ¿Seguro?»), y si dices que no, vuelve al cuadro. En «Publicar varias carpetas»
  igual: si un proyecto deja fuera algo que ya no pide nadie (ni el cuadro ni sus perfiles),
  se pregunta antes de publicar, y lo que respondas con «no» se recuerda. La
  auto-publicación nunca vuelve a publicar nada; en la línea de órdenes, `--unignore PATRÓN`.
- **Manda el cuadro**: git da preferencia al `.gitignore` sobre su lista privada, así que un
  `!importante.log` en tu `.gitignore` podría colar algo que el cuadro excluye (`*.log`).
  Antes ganaba el cuadro porque sus líneas iban al final del `.gitignore`; ahora se comprueba
  aparte, se deja fuera igualmente y se avisa.
- La lista nunca se escribe a través de un enlace, se escribe de forma atómica, conserva lo
  que hubiera en ese archivo fuera de su bloque y, en un worktree, es la compartida que git
  consulta de verdad.

## El programa sin Python

`tools/construir_exe.py` hace con PyInstaller el programa que se abre sin tener Python:
«GitPush Studio.exe» en Windows, «GitPush Studio.app» en macOS y «GitPush Studio» en Linux,
cada uno en su sistema. Se abre con doble clic o con `python tools/construir_exe.py`
(`--un-archivo` para un solo ejecutable, `--paquete` para el archivo que se adjunta a la
versión).

- **Antes de empezar** mira si están PyInstaller y customtkinter. Si falta alguno, lo dice y
  pregunta; solo lo instala con un «sí», y con el mismo Python que va a construir
  (`python -m pip install …`). Sin nadie delante que pueda contestar, no pregunta: escribe la
  orden.
- **Y lo que estorba**: si ese Python tiene instalada una copia antigua de un módulo que ya trae
  de serie (`typing`, `enum34` o `pathlib`, la misma lista que PyInstaller), lo explica y se
  ofrece a desinstalarla (`python -m pip uninstall --yes …`), también solo con un «sí». Python no
  usa esas copias, porque carga siempre las suyas, pero PyInstaller se niega a construir mientras
  estén. En un Python de conda solo dice la orden de conda.
- **Qué toca**: `dist/` (el programa y el archivo para subir) y `build/` (el trabajo de
  PyInstaller y su receta `.spec`), cada una con un `.gitignore` que deja fuera de Git todo lo
  suyo. Al reconstruir, PyInstaller sustituye lo que dejó la vez anterior (`dist/GitPush Studio`
  y `build/GitPush Studio`), así que ahí dentro no conviene guardar nada tuyo; y `--paquete`
  sustituye solo su propio archivo. Un `.gitignore` que ya estuviera no se toca (se crea en
  exclusiva, sin escribir encima ni seguir un enlace), y el resto del proyecto solo se lee.
- **Con doble clic en Windows** la consola se cierra en cuanto el programa termina, así que
  espera a que pulses Enter: tras construir, tras un error, una opción mal escrita o Ctrl+C.
  Para saber si fue un doble clic mira qué programas comparten la consola
  (`GetConsoleProcessList`): si solo están Python y su lanzador `py`, nadie más va a dejar la
  ventana abierta; si está la terminal (cmd, PowerShell…), no hace falta esperar. Si no se
  puede saber, espera. Al terminar bien, abre la carpeta con el programa señalado.
- **En un registro** (como el de GitHub), un «✔» o un «✖» que no caben en la codificación de
  la salida salen como «?» en vez de tumbar la construcción.

## Listas largas

La lista de archivos de «📦 Aplicar zip» y «📥 Aplicar TXT» (`ui/filelist.py`) es un solo lienzo
de Tk que dibuja únicamente las filas que se ven, más unas pocas por arriba y por abajo. Al
desplazarla se borran las que salen y se dibujan las que entran, así que aparece igual de rápido
con 30 filas que con 30.000, y todas se pueden marcar. Antes cada fila eran cinco widgets de
customtkinter (cada uno, un lienzo con sus formas dibujadas) y, con unas 350 filas, la ventana
se quedaba parada 4 o 5 segundos.

- **Qué fila hay en cada altura** (`ui/listlayout.py`, sin Tk): la suma acumulada de los altos
  de las filas (las que llevan un aviso debajo son más altas) y una búsqueda binaria sobre ella.
  Encontrar las filas visibles cuesta lo mismo esté la vista arriba o al final de la lista.
- **Qué hay bajo el ratón**: la fila, por la misma búsqueda, y la parte (la casilla con su
  texto, el botón o el resto) por sus coordenadas. Solo la casilla y su texto la marcan.
- **Las casillas** se leen y se marcan con `mark(ruta)`, que funciona como una variable de Tk
  (`get`/`set`): también las de las filas que no están dibujadas.
- **El alto**: lo que queda de la ventana bajo las tarjetas o, en una pantalla baja, todo el alto
  visible. La rueda baja primero la ventana hasta enseñar la lista entera y luego sus filas; al
  subir, al revés.
- **Revisar lee cada carpeta una vez** (`FolderListings`, en `core/apply_txt.py`). Para no crear
  un archivo junto a otro que solo cambia en mayúsculas, cada ruta se comprueba tramo a tramo
  contra lo que hay en cada carpeta, y antes la carpeta se volvía a leer en cada archivo. Lo
  leído solo se recuerda mientras se revisa, que no escribe nada; al aplicar se vuelve a mirar el
  disco, y la firma de cada archivo confirma que nada cambió entre medias.

## Cómo se sabe que las pruebas sirven (pruebas de mutación)

Una prueba que pasa no demuestra nada si también pasaría con el código roto. `tools/mutaciones.py`
rompe el código **a propósito**, un fragmento cada vez, y exige que alguna prueba falle: quitar
la comprobación byte a byte antes de borrar, borrar carpetas con contenido, dejar de guardar
en la copia lo ignorado que se va a pisar, aplicar lo que GitHub tiene aunque haya cambiado
desde «Comprobar», seguir un enlace al escribir el TXT, pasar a git un nombre como patrón,
mandar el token a otro servidor… Cada mutación que «sobrevive» es una prueba que falta.

Ese lote está escrito a mano: cada mutación es una protección que alguien pensó. Desde la 3.7
hay además **mutaciones automáticas** (`tools/mutaciones_auto.py`), que no dependen de que
nadie se acuerde: recorren las zonas delicadas (`tools/zonas_delicadas.json`) y rompen todo
lo que se puede romper de forma mecánica —cada condición del revés, cada «y» por «o», cada
`not` quitado, cada comparación invertida, cada `True` por `False`, cada llamada suelta,
`raise`, `continue` o `return` a mitad de función quitados, y cada `except` que deja de
capturar—, ejecutando con cada rotura las pruebas que pasan por esa línea. Por una línea del
camino de «publicar» pasan cientos, así que primero se ejecutan hasta 40, una de cada clase
de pruebas antes que dos de la misma; lo que sobrevive a esas se repite con **todas** (`--tope
0`), y solo eso cuenta como superviviente. Resultado con esta versión: **3689 roturas en los
27 archivos de las zonas; 3592 detectadas, 97 aceptadas como equivalentes y ninguna sin
detectar**. Hicieron falta las dos pasadas: más de cien sobrevivían a las 40 primeras pruebas
y las detectó alguna de las demás, o una prueba nueva escrita al verlo.

Las roturas que dan igual (el código roto hace exactamente lo mismo) están en
`tools/mutaciones_aceptadas.json`, cada una con su motivo; lo que no está ahí, cuenta. Esa
lista también se comprueba: `python tools/mutaciones_auto.py --revisar-aceptadas` ejecuta
contra cada rotura aceptada todas las pruebas que pasan por ella, y la que alguna detecta
no daba igual y sobra en la lista (la primera vez que se ejecutó encontró 12: se habían
aceptado cuando ninguna prueba las notaba, y pruebas escritas después sí; fuera de la lista,
cuentan como detectadas. Las 97 que quedan la pasan: las 87 de antes, también contra las
pruebas de la 3.8, y las 10 de la 3.9.7, contra las de esta versión).
Las dos herramientas trabajan sobre **copias** del proyecto en carpetas temporales: tu
carpeta solo se lee.

Resultado del lote escrito a mano con esta versión: **439 de 439 mutaciones detectadas**
(`tools/mutaciones_seguridad.json`:
copias de seguridad, borrado verificado, traer cambios, restaurar, publicar, vista previa, el
TXT, el lector, la revisión de secretos, la red, las descargas y qué proyectos del lote
están marcados para publicarse, el token, aplicar un zip, la ventana de la revisión de
seguridad, la torre de control, construir el programa, las listas largas y el formato de los
repositorios). Las 39 de la 3.9.7 defienden la conversión de SHA-1 a SHA-256 y la publicación
que ya no culpa a nadie: que deshacer solo devuelva lo que de verdad se movió y nunca dos
veces (ni lo que nunca empezó a moverse), que cada pieza se apunte antes de moverla, que lo
que git crea después del cambio se borre al deshacer, que no se convierta con otro programa
de git trabajando, con sparse checkout, notas, worktrees o archivos LFS sin LFS, que la
comprobación de antes de cambiar nada mire las referencias, el total, cada rama y el último
commit, que no se pierdan las marcas del índice ni la lista de «git stash», que un diario
manipulado no saque nada de `.git`, que el cerrojo cierre de verdad, que lo que manda el
cliente no cuente como el formato de GitHub, que «no lo sé» no se tome por SHA-1, que la
publicación automática nunca convierta y la de siempre pregunte, que una conversión cortada
se deshaga al publicar o traer, y que un fetch que falla (el fallo de la 3.9.6) o un rechazo
por una regla no se expliquen con otra cosa. Las 7 de la
3.9.6 defienden el id de las revisiones que llegan por GraphQL: que se pida con el campo que
GitHub mantiene (`fullDatabaseId`) y no con el que tiene anunciado que quita, que se lea de
ese mismo campo, que una revisión sin id no se guarde a medias (se pide por REST) y que no
se pida nada que nadie lee. Las 5 de la
3.9.5 defienden que la consulta GraphQL de los issues y pull requests salga bien escrita: que
a las menciones no les falte la llave de cierre (el fallo de la 3.6.0 a la 3.9.4, que mandaba
todo uno a uno por REST), que ningún bloque se quede sin cerrar o vacío y que no sobre ningún
fragmento; GitHub rechaza la consulta entera en cualquiera de esos casos. La de la 3.9.4
defiende que construir el programa no desinstale nada de tu Python sin un «sí». Las 5 de la
3.9.3 defienden que, al revisar con cada carpeta leída una sola vez, un nombre con otras
mayúsculas no cuente como el mismo archivo, lo leído de una carpeta no se use para otra y una
ruta que sale del proyecto no pase la comprobación del sitio real; y que en la lista nueva
pulsar una casilla marque esa fila (no la de al lado: se borraría otro archivo) y «Ver cambios»
no toque la casilla. Las 4 de la 3.9.2 defienden que
construir el programa no instale nada sin un «sí», no escriba encima de un `.gitignore` que ya
estaba en `dist/` o `build/` (ni siga un enlace), que empaquetar no borre los paquetes de los
otros sistemas y que, con doble clic, la ventana no se cierre sin dejar leer el error. Las 7 de
la 3.9 defienden que la torre de control solo
mire: que su «git status» no reescriba el índice de tu carpeta, que el token solo vaya a
«ls-remote» si el perfil lo usa, que no se abra la ventana de credenciales, que a GitHub solo
se le pregunte (GET), que solo se abran direcciones web, que lo que parece un ejemplo no
cuente como secreto y que «GitHub va por delante» no se quede en «no se pudo mirar». Las 3 de
la 3.8.2 defienden que «Marcar todos» en la revisión de seguridad marque
de verdad (lo que creías fuera no se publique), que «Desmarcar todos» desmarque y que lo
marcado llegue a la respuesta de la ventana. Las 20 de la 3.8 defienden que
aplicar un zip no borre lo que no marcaste (ni lo que viene en el zip o ignoras), no pise
tu .env, no escriba dentro de .git ni con un zip cambiado o dañado, ni si la carpeta cambió
entre revisar y aplicar, no siga sin copia de seguridad, no borre después de un fallo ni lo
que cambió tras la copia, y que la ventana no traiga nada marcado para borrar ni el «Sí»
por defecto. Las 10 de la 3.7.1 defienden que un token nuevo
se guarde se cierre como se cierre la ventana (con «Cerrar», sola al arrancar la publicación
o al cerrar la aplicación), que uno que GitHub rechaza no sustituya al que funciona, que un
campo vacío no borre el guardado, que una contraseña pegada por error no se mande a GitHub,
que «Recordar el token» desmarcado se respete y que el token caducado se avise al abrir. Las
55 de la 3.7 defienden que nada se borre, se
escriba ni se copie a través de un enlace a otra carpeta (al traer cambios, al recuperar un
respaldo, en el borrado verificado, en la copia y al calcular lo que está en riesgo), que una
carpeta cambiada por un enlace después de preparar el plan detenga el borrado, que lo
apartado no vuelva a través de un enlace que puso GitHub, que una lista privada ilegible no
se tome por vacía, que un archivo que no se deja borrar no se calle, que una clonación
fallida borre su carpeta temporal y nunca el destino (ni lo que apareció en él), que un
submódulo que llega tenga su carpeta y que la suya con contenido no se quite, que una carpeta
de partes que no se puede mirar no se dé por nuestra, que un corchete sin cerrar, una
barra dentro de un conjunto o una barra invertida suelta se lean como los lee git; que un
fallo de git al contestar (qué hay en el índice, qué está sin rastrear, si hay conflictos, qué
trae la otra versión, si un commit o una rama existen, qué remoto tiene la carpeta, qué casa
con lo excluido, qué cambiaría en GitHub) no se tome por una respuesta vacía; que lo marcado
en la revisión de seguridad se quede fuera también al elegir Git LFS, que «Continuar» no
esconda nada y que «Detener» con una pregunta o la vista previa abiertas detenga de verdad;
que el temporal del TXT no se publique desde una subcarpeta; que un repositorio anidado que
no se puede sacar de lo que se sube detenga la publicación; que un respaldo antiguo no se dé
por recuperado si git no escribió los archivos; que un archivo con comillas en el nombre no
se guarde con el contenido de otro; que al traer cambios no se escriban versiones viejas si
git no pudo apuntar las nuevas; y que una instantánea que no baja devuelva la anterior a su
sitio. Las 19 de
la 3.6.2 defienden lo que se ignora en
«Publicar varias carpetas»: que lo de los perfiles de cada proyecto (y solo de los de su
carpeta) no se publique, que lo decidido no se vuelva a preguntar y lo que pide un perfil no
se ofrezca, que del proyecto del formulario solo se ofrezca lo que quitaste del cuadro y su
perfil viejo no lo deshaga, que «sí» vuelva a publicarlo y «no» lo deje fuera (de vuelta al
cuadro en el del formulario, apuntado en los demás), que la pregunta no se salte ni vaya
por defecto, que lo escrito en el cuadro del diálogo cuente al publicar y no se pierda al
cerrar, que lo que el formulario aún no había enseñado no se tome por quitado, y que lo que
la revisión deja fuera en una fila no acabe en el perfil ni en el cuadro de otra carpeta. Las 26 nuevas de la 3.6.1 defienden que un commit en dos
pull requests y una mención a dos issues salgan en los dos, que dos entradas sin
identificador no se pisen, que una descarga a medias de la 3.6.0 se ponga al día tirando
solo lo que podía estar mal (ni más, ni menos) y se ofrezca para seguir, que una identidad
estropeada no rompa la apertura del almacén ni se tome por otra, que una lista de
GraphQL solo se dé por entera si GitHub lo dice, que no todo se vuelva a pedir uno a uno,
que una lista que no cabe no haga dejar GraphQL y que fallar con todo sí (tras 3 lotes
seguidos, no sueltos), y que el aviso de por qué se dejó GraphQL llegue al progreso, a la
ventana, a la consola y a `issues-txt` (una vez, no en cada progreso), igual que la espera
de GitHub mientras dura. Las 13 nuevas de la 3.6 defienden el planificador y los
límites: que al retomar se vuelva a pedir la página anterior, que una tanda de eventos no
adelante el cursor de más, que lo que GraphQL no pudo traer vaya por REST (también el último
lote si GraphQL deja de servir), que cerrar o «Detener» confirme lo pendiente y que una
página o un lote que falla al guardarse no quede a medias, que el número de conexiones a la
vez limite de verdad, baje una sola vez por ráfaga y no vuelva a subir hasta donde GitHub
protestó, que una respuesta desmesurada devuelva su puesto, que GraphQL no ocupe todas las
conexiones mientras otros esperan y que un error pare las demás consultas. Las 17 de la 3.5
defienden la descarga rápida: que
los eventos en paralelo comprueben que nada corrió de sitio, que la cola recoja lo creado
durante la descarga, que al retomar se vuelva a pedir la página anterior y el cursor no
salte páginas que aún no llegaron, que lo que GraphQL no trajo (no cabía, o falló) no se dé
por hecho, que los bots se llamen como en REST, que un «última página» de otro servidor no se
use, que las conexiones compartan los límites y esperen todas, que el error de una no se
ignore, que sin token no se intente GraphQL y que mirar si hay una descarga a medias ni la
vacíe ni deje de marcar sus opciones. Las 16 de la 3.4 defienden el volcado de issues y pull
requests: que el token nunca siga una redirección ni un enlace a otro servidor, que una respuesta
desmesurada o una bomba gzip no llenen la memoria (el tope se aplica mientras se descomprime),
que se espere a la cuota, que una conexión a medio leer no se reutilice, que reanudar vuelva a
pedir la página en curso y no tire lo descargado, que nunca pise un archivo tuyo ni escriba a
través de un enlace, que lo escrito por alguien nunca empiece en la primera columna, que no
pasen caracteres de control, que se tachen los secretos del código citado, que las respuestas
vayan en su hilo y que, guardado dentro del proyecto, no se publique. Las 51 de la 3.3 defienden aplicar un TXT (nunca fuera
de la carpeta ni a través de un enlace, nada si algo cambió entre revisar y aplicar, una nota
nunca vacía un archivo), los secretos tachados (que ninguno llegue al TXT, ni partido entre
bloques), las partes, el TXT leído de git, Git LFS (todo o nada), el historial (los respaldos
locales no cuentan como publicados), el vigilante, el git rápido (nunca pisa tu
configuración) y que nunca se publique en el repositorio equivocado (sin nadie que decida,
con la auto-publicación, con `--yes`, al cerrar la pregunta, al cambiar de carpeta a mitad de
una comprobación). Una pasada completa tarda ~15 min: las pruebas de tuberías desbloquean al
lector colgado en vez de esperar al tope de 15 minutos. Antes, de la 3.2: las 27 que defienden el TXT sin límites: que un archivo
grande se copie entero y solo hasta lo que medía al abrirlo, que un carácter partido entre
bloques no se pierda, que el ANSI no se confunda con un UTF-8 roto, que «Detener», el disco
lleno y la reserva de espacio dejen el TXT anterior intacto, que la lectura por delante tenga
tope y que el ritmo de hilos se decida midiendo. Otras 14 defienden lo que no se publica sin
`.gitignore`: que se guarde, que no se quede escrito en el `.gitignore`, que un cuadro vacío
no lo vuelva a publicar y que hacerlo pida confirmación, que un «!» no lo cuele, que no se
escriba a través de un enlace ni donde git no mira. Llegar ahí no fue gratis: las
primeras rondas dejaron vivas mutaciones que destaparon huecos reales (un respaldo sin el
submódulo, tres respaldos en el mismo minuto, operaciones a medias que nadie probaba, un
`$` que rebajaba contraseñas…), y cada una tiene ahora su prueba. Tras cambiar el código,
`python tools/mutaciones.py --comprobar` dice qué mutaciones hay que rehacer porque el
fragmento ya no existe.

## Mapa del código

Qué hace cada archivo. `core/` no importa nada de la interfaz ni ninguna librería de fuera:
se puede usar entero desde la línea de órdenes o desde otro programa.

```
gitpush_studio/
├── __init__.py          nombre y versión
├── __main__.py          python -m gitpush_studio  → interfaz gráfica
├── cli.py               python -m gitpush_studio.cli → publish | batch | scan | pack | apply-txt
│                        | apply-zip | analyze | scan-history | issues-txt | why | status | pull
│                        | versions | restore | repos | branches | release | tower
├── core/                cero tkinter, cero dependencias externas
│   ├── errors.py        StepError · Cancelled · Blocked
│   ├── fs.py            tamaños, binarios, rutas, nombres que no son UTF-8
│   ├── desktop.py       abrir un archivo · «abrir ubicación» con el archivo seleccionado
│   │                    (shell de Windows por ctypes · Finder · FileManager1 por D-Bus)
│   ├── atomic.py        escrituras atómicas · creación exclusiva · temporales olvidados
│   ├── urls.py          parseo de URLs/usuarios de GitHub
│   ├── refnames.py      nombres de rama válidos con las reglas de git (sin procesos)
│   ├── ignore.py        IgnoreMatcher (reglas de git) · quitar del .gitignore lo que
│   │                    ahora va a la lista privada (el resto, byte a byte igual)
│   ├── exclude.py       lo que no se publica, en la lista privada de git
│   │                    (.git/info/exclude): nunca en el .gitignore, solo crece
│   ├── batch.py         varias carpetas a una misma cuenta: validar · resolver URLs · plan
│   ├── batch_ignore.py  lo que deja fuera cada proyecto del lote · qué vuelve a publicarse
│   ├── reader.py        lectura por lotes con memoria acotada y ritmo MEDIDO (1 hilo si abrir
│   │                    es instantáneo, hasta 16 si cada apertura espera al antivirus);
│   │                    nunca sigue enlaces ni abre tuberías
│   ├── textenc.py       ¿texto o binario? UTF-8 / UTF-16 (con y sin BOM)
│   ├── txtbody.py       el contenido de cada archivo en el TXT, por bloques: UTF-8 tal cual,
│   │                    UTF-16 y ANSI (cp1252) convertidos, caracteres partidos recompuestos
│   ├── walk.py          recorrido scandir (.gitignore anidados) · project_entries · árbol · huella
│   ├── secret_rules.py  qué es un secreto: formatos de proveedor, nombres, jueces de valores
│   ├── scan.py          revisión de seguridad: todo el contenido, por trozos, con presupuesto
│   ├── history_scan.py  secretos en TODO el historial: commit de entrada y si sigue
│   ├── lfs.py           archivos de más de 100 MB por Git LFS (todo o nada)
│   ├── why.py           ¿por qué no se sube? (la regla exacta, con archivo y línea)
│   ├── snapshot.py      descarga por .tar.gz (sin git) con extracción segura y todo-o-nada
│   ├── preamble.py      presentación en prosa y resumen final de los TXT
│   ├── txtformat.py     el formato del TXT: lo que escribe pack y el lector tolerante de lo
│   │                    que devuelve una IA (``` de Markdown, sin rayas, texto alrededor…)
│   ├── diff.py          diferencias línea a línea (Myers, memoria lineal, presupuesto)
│   ├── apply_txt.py     aplicar un TXT de vuelta: rutas seguras, línea a línea, copia previa;
│   │                    al revisar, cada carpeta se lee una vez (FolderListings)
│   ├── zipsource.py     el zip de una versión, leído sin fiarse de él: rutas que se salen,
│   │                    .git, enlaces, cifrados, repetidos, tamaños; contenido comprobado
│   │                    (CRC) y el zip igual que cuando se revisó
│   ├── zipproject.py    ¿de qué proyecto es el zip? (la carpeta que ya tiene sus archivos) ·
│   │                    la versión de su nombre · el mensaje sacado de su README
│   ├── apply_zip.py     aplicar el zip: lo que cambia y lo nuevo, byte a byte; lo ignorado no
│   │                    se toca; no se borra nada sin marcar; copia exacta previa; nada si
│   │                    algo cambió entre revisar y aplicar
│   ├── redact.py        tachar secretos en el TXT y recuperarlos al aplicar
│   ├── txtchanges.py    el TXT de «solo lo que cambió» (enteros o solo diferencias)
│   ├── txtparts.py      el TXT repartido en partes (tokens estimados, archivos enteros)
│   ├── gitblobs.py      leer de git lo que no cambió (un proceso; idéntico, comprobado)
│   ├── pack.py          consolidar a TXT (proyecto, cada repo, perfil entero): sin límite,
│   │                    atómico, con progreso, «Detener» y freno antes de llenar el disco
│   ├── net.py           HTTP con redirecciones seguras, tope de tamaño y Retry-After
│   ├── urls.py          URLs de GitHub: el mismo repositorio escrito de mil formas, sin tokens
│   ├── git.py           Git (run/stream/read_blobs/commit_tree) · parsers puros
│   │                    · auth por entorno (solo github.com) · clone_repo · BulkCloner
│   ├── gitspeed.py      git status rápido (untrackedCache/fsmonitor) solo si es seguro
│   ├── watch.py         vigilar la carpeta sin sondear (inotify / ReadDirectoryChangesW)
│   ├── versions.py      las dos versiones de un archivo en la vista previa
│   ├── startup.py       abrir la app al iniciar Windows (clave Run del usuario)
│   ├── updates.py       ¿hay versión nueva? (una vez al día, solo si lo pides)
│   ├── gitobj.py        identificadores de blobs de git calculados en Python (verificación)
│   ├── safekeeping.py   copia EXACTA en una rama de respaldo que no se publica · borrar solo
│   │                    lo guardado · recuperar un respaldo · archivos en riesgo
│   │                    · repositorios anidados · guardián de cambios durante la operación
│   ├── integrate.py     traer cambios sin hacer commit de lo tuyo (merge-tree + 3 vías)
│   ├── github.py        API mínima (REST + GraphQL con respaldo a REST) · repos · Pages
│   ├── ghtoken.py       el token que escribes: ¿tiene forma de token?, ¿lo acepta GitHub?,
│   │                    ¿se guarda? (uno nuevo sí, salvo que GitHub diga que no vale)
│   ├── secrets.py       DPAPI / llavero macOS (por stdin) / secret-tool / b64 (avisable)
│   ├── config.py        carga con copia de seguridad · tipos validados · guardado atómico
│   ├── diaglog.py       registro de diagnóstico con rotación y sin secretos
│   ├── licenses.py      catálogo de licencias · texto incluido o descargado · LICENSE exclusivo
│   ├── publish.py       PublishJob · Callbacks · STEPS (13) · publish · publish_many
│   ├── remotes.py       ¿la carpeta ya publica en OTRO repositorio? (nunca se cambia solo)
│   ├── objectformat.py  SHA-1 o SHA-256: el formato de la carpeta y el de GitHub (también
│   │                    vacío), y los errores de formatos distintos
│   ├── convertformat.py convertir el repositorio de la carpeta al otro formato sin tocar sus
│   │                    archivos: comprobado antes de cambiar nada, con diario (se deshace
│   │                    entero si falla o se corta) y el anterior guardado en .git
│   ├── interlock.py     cerrojo entre procesos que el sistema suelta solo si el proceso muere
│   ├── tower.py         torre de control: el estado de todos los proyectos sin cambiar nada
│   │                    (git sin cerrojos, ls-remote en vez de fetch, a GitHub solo GET)
│   ├── ghsession.py     la API de GitHub para descargas largas: una conexión, gzip con tope,
│   │                    «Link», esperas por la cuota (compartidas), proxy, el token solo a la API
│   ├── ghlimits.py      los límites de GitHub compartidos: cuota, «ve más despacio» y cuántas
│   │                    consultas a la vez (AIMD con techo, como el control de congestión de TCP)
│   ├── ghpool.py        varias conexiones a la vez (hilos con su sesión; «Detener» llega a todos)
│   ├── ghsched.py       el planificador: muchas fuentes de consultas, las mismas conexiones
│   ├── ghgraphql.py     revisiones, commits y menciones por lotes de GraphQL: un alias por
│   │                    issue/PR, fragmentos, tamaño de lote que se ajusta solo (lo que no cabe, REST);
│   │                    las llaves de la consulta, siempre por `_block` (nunca a mano); el id
│   │                    de cada revisión, con `fullDatabaseId` (el que GitHub mantiene)
│   ├── ghrecords.py     lo justo de cada cosa, igual venga por REST o por GraphQL
│   ├── ghstore.py       lo descargado, en SQLite (confirmado por tandas; para seguir donde se quedó)
│   ├── ghfetch.py       qué se descarga y cómo: los listados y lo de cada PR como fuentes del
│   │                    planificador, a la vez y sin saltarse nada
│   ├── ghrender.py      el TXT del historial: índice, conversaciones, hilos, sin ambigüedad
│   ├── ghdump.py        el volcado entero: repositorio → almacén → TXT, sin pisar nada
│   ├── sync.py          traer cambios de GitHub: inspect (qué pasaría en cada modo) · apply
│   ├── history.py       list_versions · restore_version · restore_backup · describe_changes
│   ├── release.py       suggest_tag · create_release (etiqueta + Release + zip)
│   ├── languages.py     59 lenguajes: comentarios, cadenas, docstrings, extensiones, shebangs
│   ├── linecount.py     código / comentario / en blanco enmascarando con expresiones en C
│   ├── gitstats.py      historial en flujo: personas (unión de alias), meses, horas, archivos
│   ├── analytics.py     análisis del proyecto: lenguajes, generado, duplicados, TODO
│   └── report_html.py   informe HTML autónomo (CSP estricta, sin red) y JSON
├── informe/plantilla.html   el informe: gráficos SVG propios, tema claro/oscuro, accesible
├── assets/              el icono: .png, .ico (Windows) e .icns (macOS), dibujados por
│                        tools/crear_icono.py sin librerías
└── ui/                  solo widgets y callbacks
    ├── theme.py · widgets.py · base.py · console.py · help.py · jobs.py
    ├── token_field.py   el campo del token de cada ventana: lo nuevo se comprueba y se
    │                    guarda, también si cierras enseguida; avisa si el guardado caducó
    ├── diffview.py      diferencias con colores (solo lectura, se pueden copiar)
    ├── listlayout.py    la geometría de una lista larga, sin Tk: qué fila cae en cada altura
    │                    (sumas acumuladas y búsqueda binaria), dónde va cada parte, recortes
    ├── filelist.py      la lista de archivos de «Aplicar zip» y «Aplicar TXT»: un lienzo que
    │                    solo dibuja las filas que se ven (aparece al instante, con miles)
    ├── winshell.py      Windows por ctypes: soltar carpetas y el icono de la bandeja
    ├── app.py           ventana principal: compone las piezas de abajo
    ├── app_form.py      el formulario (estado, licencia, modo, ignorar)
    ├── app_profiles.py  perfiles guardados y token
    ├── app_dialogs.py   abrir cada herramienta una sola vez
    ├── app_publish.py   analizar y publicar (una, marcadas, varias carpetas)
    ├── app_auto.py      auto-publicación (vigilante en tiempo real + ronda periódica)
    ├── app_windows.py   escritorio: atajos, soltar, bandeja, inicio, versiones nuevas
    └── dialogs/         batch · preview · review · clone · bulk_clone · consolidate · pages
                         · create_repo · sync · history · branches · release · analytics
                         · apply_txt · apply_zip · history_scan · why · remote · issues_txt
                         · tower · objectformat (¿convierto el repositorio de la carpeta?)
tools/
├── benchmark.py         proyecto sintético grande y tiempos de cada operación
├── estatico.py          revisión estática sin instalar nada: nombres sin definir, lo que
│                        Python 3.9 no entiende, texto sin codificación, caracteres invisibles
├── cobertura.py         qué líneas ejecutan las pruebas; exige ENTERAS las zonas delicadas
├── zonas_delicadas.json lo que borra o sobrescribe archivos y lo que decide qué se publica
├── mutaciones.py        pruebas de mutación escritas a mano: rompe el código a propósito y
│                        exige que las pruebas lo detecten
├── mutaciones_seguridad.json   esas mutaciones (el código que borra, pisa o publica archivos)
├── mutaciones_auto.py   las automáticas: rompe TODO lo rompible de las zonas delicadas
├── mutaciones_aceptadas.json   las roturas que dan igual, cada una con su motivo
├── copias.py            cada trabajador rompe y prueba una COPIA del proyecto, nunca el tuyo
├── consola.py           la salida de las herramientas no falla por un «✔» en Windows
├── crear_icono.py       dibuja el icono (PNG, ICO e ICNS escritos a mano)
└── construir_exe.py     el programa sin Python (PyInstaller) para Windows, macOS o Linux, en
                         dist/ y build/ (fuera de Git) y, con --paquete, el archivo que se
                         adjunta a la versión. Con doble clic dice lo que falta (y lo que
                         estorba), abre la carpeta del programa y no se cierra sin dejar leer
.github/workflows/pruebas.yml       las pruebas en Windows y Linux, con cada cambio
.github/workflows/binarios.yml      el programa para Windows, macOS y Linux al publicar una
                                    etiqueta «v…», cada uno si las pruebas pasan en su sistema
docs/GUIA.md             esta guía
docs/capturas/           las capturas del README (la aplicación de verdad, con proyectos de prueba)
CHANGELOG.md             lo que cambia en cada versión
GitPushStudio.pyw        doble clic para abrir la aplicación (sin consola; .py: con consola)
tests/                   2482 pruebas; las de seguridad comparan FOTOS completas de
                         carpeta y remoto antes/después (nada cambia fuera de lo aprobado).
                         No dependen de la configuración de git del equipo (`__init__.py`)
├── test_git_faults.py   cada orden de git de cada operación falla una vez: no se pierde
│                        nada, y lo que pasa en cada caso es lo que está revisado
├── test_git_faults_publish.py   lo mismo al publicar: lo excluido nunca llega a GitHub
├── test_git_answers.py  «no lo sé» no es «no»: qué se hace cuando git no contesta
├── test_through_links.py    nada se borra ni se escribe a través de un enlace a otra carpeta
├── test_pull_merge.py   traer cambios, caso a caso: lo que GitHub borró, añadió o cambió,
│                        enlaces, submódulos, historias separadas, git que no contesta
├── test_pull_plan_edges.py  …y los bordes del plan que salieron de romperlo línea a línea
├── test_clone_safety.py clonar y poner al día nunca borran lo que ya había en el destino
├── test_backups_edges.py · test_atomic.py · test_publish_edges.py · test_apply_txt_edges.py
│                        · test_exclusions_edges.py · test_snapshot_edges.py · test_zone_edges.py:
│                        los bordes del código que borra, pisa o publica que antes no
│                        ejecutaba ninguna prueba
├── test_herramientas.py las herramientas de tools/ ven lo que tienen que ver
├── test_windows_only.py lo que solo se puede comprobar en un Windows de verdad
├── test_apply_txt.py    aplicar un TXT: nunca fuera, nunca a través de enlaces, línea a
│                        línea byte a byte, copia previa, nada si algo cambió entre medias
├── test_listlayout.py · test_ui_filelist.py   la lista larga: qué fila hay en cada altura
│                        (contra la cuenta fila a fila, en miles de casos al azar), solo se
│                        dibuja lo que se ve, cada clic marca su fila, la rueda y el alto
├── test_folder_listings.py   revisar leyendo cada carpeta una vez da las mismas respuestas, y
│                        al aplicar se vuelve a mirar el disco
├── test_zipsource.py · test_apply_zip.py · test_zipproject.py · test_ui_apply_zip.py
│                        aplicar un zip: nombres peligrosos, enlaces, cifrados o dañados; nada
│                        fuera, nada ignorado, nada borrado sin marcar; foto de la carpeta
│                        antes y después; cada orden de git falla una vez y no se pierde nada
├── test_txt_for_ai.py   ningún secreto llega al TXT tachado; partes que nunca se aplican
│                        como archivo entero; solo lo que cambió
├── test_safety.py       publicar/traer/restaurar nunca borra ni pisa nada sin permiso
├── test_backups.py      copias exactas, invisibles, verificadas antes de borrar
├── test_pack_safety.py  el TXT no escribe fuera, no sigue enlaces, no se cuelga
├── test_txt_unlimited.py    archivos de 40 MB enteros sin cargarlos, TXT de más de 100 MB,
│                        bloques de 1 byte = archivo entero, UTF-16/ANSI, «Detener», disco
├── test_scan.py         lo que la revisión se dejaba y lo que marcaba de más
├── test_ignore_vs_git.py    patrones y .gitignore anidados contra git real
├── test_private_excludes.py lo del cuadro no llega a GitHub ni por su nombre, en ningún
│                        commit; tu .gitignore intacto; un «!» no lo cuela
├── test_fuzz.py         fuzzing propio de todo lo que lee datos ajenos
├── test_net.py          token solo a GitHub, redirecciones, respuestas rotas, procesos colgados
├── test_remotes.py      nunca se publica en el repositorio equivocado (ni con --yes, ni solo)
├── test_objectformat.py el formato de la carpeta y el de GitHub (también vacío); los textos
│                        con los que git dice que no casan; lo que manda el cliente no cuenta
├── test_convertformat.py · test_convertformat_edges.py   convertir de SHA-1 a SHA-256 y al
│                        revés: los archivos, ni un byte ni una fecha; ida y vuelta, los mismos
│                        identificadores; si no es seguro, .git byte a byte; un fallo en cada
│                        paso o un corte de luz antes o después de cada pieza (también a mitad
│                        de deshacer): todo como estaba; un diario manipulado no saca nada de .git
├── test_publish_objectformat.py · test_ui_objectformat.py   publicar en un GitHub SHA-256
│                        (el caso del usuario de la 3.9.6), preguntando; decir que no o cerrar
│                        no cambia nada; un fetch que falla para antes del commit
├── test_ghdump.py       el historial a TXT contra un GitHub falso (fakegithub.py): el token
│                        nunca sale de la API, cuota, bomba gzip, reanudar = mismo TXT
├── test_ghquery.py      toda consulta GraphQL posible: bien escrita, válida, sin campos que
│                        GitHub vaya a quitar ni campos que nadie lea
├── test_graphqlsyntax.py · test_fakegraphql.py   el GraphQL del GitHub falso: lee cada
│                        consulta con la gramática de GraphQL (graphqlsyntax.py), la valida
│                        contra la parte del esquema de GitHub que usa la app y da solo lo
│                        que se pide (fakegraphql.py), como el de verdad
├── test_ui_layout.py    las ventanas caben en la pantalla (también con el escalado de
│                        Windows) y los botones nunca quedan dentro de lo que se desplaza
├── test_construir_exe.py   la orden de PyInstaller en cada sistema, el archivo que se sube a
│                        la versión, que el flujo de GitHub solo construye tras las pruebas,
│                        que sin un «sí» no instala nada, que con doble clic espera tras
│                        cualquier fallo y que Git no ve nada de lo generado
├── test_tower.py · test_ui_tower.py   la torre de control: lo que dice cada comprobación, y la
│                        foto de la carpeta, su .git y el remoto antes y después (solo mira)
├── test_ui_review.py    la revisión de seguridad: «Marcar todos» y «Desmarcar todos» solo
│                        tocan su grupo, y la ventana responde con lo que queda marcado
├── test_ghtoken.py · test_ui_tokens.py   el token nuevo se guarda en las seis ventanas que
│                        lo piden (también al cerrar enseguida); lo rechazado, una contraseña
│                        pegada por error o un campo vacío no tocan el guardado
└── …                    flujo, analíticas, licencias, interfaz sin pantalla, etc.
```
