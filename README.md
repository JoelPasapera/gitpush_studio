<h1 align="center">GitPush Studio</h1>

<p align="center">
  <b>Tus proyectos en GitHub, sin abrir la terminal.</b><br>
  Eliges la carpeta, ves exactamente qué va a cambiar y lo subes con un clic.<br>
  Y antes de pisar o borrar un solo archivo, guarda una copia exacta.
</p>

<p align="center">
  <img alt="Versión 3.9.7" src="https://img.shields.io/badge/versi%C3%B3n-3.9.7-1f6feb">
  <img alt="Python 3.9 o superior" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&amp;logoColor=white">
  <img alt="Windows, macOS y Linux" src="https://img.shields.io/badge/escritorio-Windows%20%C2%B7%20macOS%20%C2%B7%20Linux-6e7781">
  <img alt="2482 pruebas automáticas" src="https://img.shields.io/badge/pruebas-2482-2ea44f">
</p>

<p align="center">
  <img src="docs/capturas/01-ventana-principal.png" width="900"
       alt="Ventana principal de GitPush Studio justo después de publicar: la carpeta del proyecto, la identidad de git, el repositorio de GitHub y la consola con los últimos pasos">
</p>

## ¿Qué es?

GitPush Studio es una aplicación de escritorio para **publicar proyectos en GitHub sin saber
git**. Está pensada para quien quiere tener su trabajo en GitHub —un portafolio, las prácticas
de clase, una web, un proyecto personal— sin miedo a romper nada:

- antes de subir, te enseña **archivo por archivo qué va a cambiar** en GitHub, con las
  diferencias línea a línea, y puedes dejar fuera lo que quieras;
- **revisa que no se escape** un token, una contraseña, una llave privada o un archivo
  demasiado grande;
- y **nunca borra ni pisa un archivo** sin haber guardado antes una copia exacta.

Por debajo usa git de verdad: tus proyectos quedan como repositorios normales, que puedes seguir
usando con cualquier otra herramienta. Para lo que git no hace (crear el repositorio, publicar
una web o una versión) habla con la API de GitHub.

## Lo que puedes hacer

| Función | En qué consiste |
|---|---|
| 🚀 **Publicar con un clic** | Una carpeta, varios perfiles marcados o un lote de carpetas sueltas, cada una a su repositorio. Crea en GitHub los que falten. |
| 🗼 **Torre de control** | Todos tus proyectos en una pantalla: lo que tienes sin subir, si GitHub va por delante, si tu web responde, si fallaron las pruebas en GitHub y si hay posibles secretos. |
| 👁 **Ver antes de subir** | Qué se crea, qué cambia y qué se borraría en GitHub, con sus diferencias. Cada archivo tiene su botón para dejarlo fuera. |
| 🛡 **Revisión de seguridad** | Tokens de GitHub, AWS, Google, Stripe, OpenAI…, llaves privadas, contraseñas en un `.env`, archivos de más de 50 MB. Con nivel de confianza, para no asustarte con ejemplos. |
| ⏪ **Volver atrás** | Cada publicación es una versión a la que puedes volver; lo que tenías queda en una rama de respaldo. |
| ⬇⬆ **Traer cambios de GitHub** | Lo que se cambió en la web o en otro equipo, combinado con lo tuyo sin hacer commits por ti. |
| 📦 **Aplicar un zip como nueva versión** | Sueltas el zip con el proyecto entero y ves qué cambia, qué es nuevo y qué ya no viene, antes de escribir nada. |
| 📄 **Trabajar con una IA** | Todo el proyecto en un TXT, con los secretos tachados, y lo que la IA te devuelva se aplica de vuelta archivo a archivo. |
| 📊 **Analizar un proyecto** | Lenguajes, líneas de código, duplicados e historial, en un informe HTML que no se conecta a nada. |

Y además: clonar un repositorio o todos los de una cuenta, publicar versiones (Releases),
activar GitHub Pages, ramas, volcar issues y pull requests a un TXT, buscar secretos en todo el
historial, «¿por qué no se sube este archivo?», auto-publicación y, en Windows, arrastrar
carpetas y zips a la ventana, icono en la bandeja del sistema y arranque con el equipo.

## Cómo se abre

### En Windows

1. **Instala Python 3.9 o superior** desde [python.org](https://www.python.org/downloads/) (en el
   instalador, marca «Add python.exe to PATH») y **Git** desde
   [git-scm.com](https://git-scm.com/download/win).
2. **Descarga el proyecto**: botón verde **Code → Download ZIP**, y descomprímelo donde quieras.
3. **Solo la primera vez**, instala la librería de la interfaz. Abre una terminal en esa carpeta
    (en el Explorador, escribe `cmd` en la barra de direcciones y pulsa Enter) y ejecuta:

    ```
    pip install customtkinter
    ```

    Si `pip` no se reconoce, usa `py -m pip install customtkinter`. Y si te lo saltas, la
    propia aplicación te avisa con la orden exacta.

4. **Haz doble clic en `GitPushStudio.pyw`.** Se abre la ventana, sin consola negra detrás.

> [!TIP]
> ¿No se abre? Haz doble clic en **`GitPushStudio.py`**: es lo mismo, pero con la consola a la
> vista, y ahí sale el motivo.

**Sin instalar Python.** Cada versión publicada en [Releases](../../releases) con una etiqueta
`v…` trae el programa ya hecho para los tres sistemas:

| Sistema | Descarga | Qué abrir |
|---|---|---|
| Windows | `GitPush-Studio-windows.zip` | **`GitPush Studio.exe`**, dentro de la carpeta |
| macOS (Mac con chip de Apple, M1 o posterior) | `GitPush-Studio-macos.zip` | **`GitPush Studio.app`**. La primera vez macOS la bloquea porque no está firmada: ábrela desde *Ajustes del Sistema → Privacidad y seguridad → Abrir igualmente* |
| Linux | `GitPush-Studio-linux.tar.gz` | **`GitPush Studio`**, dentro de la carpeta (Ubuntu 22.04 o más nuevo, y las distribuciones de esa época en adelante) |

Git sigue haciendo falta, porque la aplicación lo usa para todo lo que tiene que ver con
repositorios. Los tres se construyen solos, y cada uno solo si las pruebas pasan en su sistema.
Para hacerlo tú mismo: doble clic en `tools/construir_exe.py` (o `python tools/construir_exe.py`
en una terminal). Si falta PyInstaller, se ofrece a instalarlo; al terminar abre la carpeta con
el programa, en `dist/`, que Git no sube.

### En macOS y Linux

Con el programa ya hecho de la tabla de arriba no hace falta nada más. Desde el código:

```
python3 -m pip install customtkinter
python3 GitPushStudio.pyw          # o bien: python3 -m gitpush_studio
```

En Linux, si falta Tk: `sudo apt install python3-tk` (Debian, Ubuntu) o el paquete equivalente
de tu distribución.

Tus perfiles y ajustes se guardan en la carpeta `.gitpush_studio` de tu carpeta personal.

## Cómo se usa

### 1. Rellena el formulario, una sola vez

En la ventana principal (la de arriba) eliges la **carpeta del proyecto**, escribes tu **nombre y
correo** para git y la **URL del repositorio** de GitHub. Si el repositorio aún no existe,
«➕ Crear repositorio nuevo…» lo crea con tu token. Con «💾 Guardar perfil actual» queda
guardado: la próxima vez basta con hacer clic en su nombre, en la lista de la izquierda.

### 2. Pulsa «🚀 Publicar en GitHub»

Lo primero es la revisión de seguridad. Si algo parece un secreto o pesa demasiado, te lo enseña
con el motivo y decides: dejarlo fuera de GitHub (sin borrarlo de tu equipo) o seguir. Lo que
solo parece un ejemplo viene sin marcar, y con «Marcar todos» o «Desmarcar todos» decides de
una vez sobre un grupo entero.

<p align="center">
  <img src="docs/capturas/04-revision-de-seguridad.png" width="560"
       alt="Revisión antes de publicar: un vídeo de 62 MB y cuatro posibles secretos (un token de GitHub en js/config.js, una llave SSH, un credentials.json y una contraseña de ejemplo sin marcar), con los botones «Marcar todos» y «Desmarcar todos»">
</p>

### 3. Mira qué va a cambiar

La vista previa enseña qué archivos se crean y cuáles cambian (y, en modo espejo, cuáles se
borrarían en GitHub). Cada uno tiene su botón para dejarlo fuera de esta publicación, y «Ver»
abre sus diferencias línea a línea. Todavía no se ha subido nada: si cancelas, tu carpeta se
queda como está.

<p align="center">
  <img src="docs/capturas/02-vista-previa.png" width="640"
       alt="Vista previa de cambios: tres archivos nuevos y dos modificados, cada uno con sus botones «No subir» o «No actualizar» y «Ver»">
</p>

<p align="center">
  <img src="docs/capturas/03-diferencias.png" width="760"
       alt="Diferencias de index.html: en rojo la línea que sale y en verde las que entran, con los números de línea de antes y de después">
</p>

### 4. Publica

«🚀 Publicar estos cambios» y listo. La consola va contando cada uno de los 13 pasos, de
comprobar que git está instalado a subir a GitHub; al terminar, el indicador de arriba pasa a
«Publicado con éxito» y «🌐 Abrir repositorio» te lleva a GitHub.

## Más herramientas

Casi todas están en la barra lateral, bajo **Herramientas**; «🌍 Publicar como web…» y
«🌿 Ramas…» están junto al repositorio, en el formulario, igual que la auto-publicación.

### 🗼 Torre de control

Todos tus proyectos en una sola pantalla, para ver de un vistazo qué tienes a medias: lo que
está sin subir, si GitHub va por delante (alguien publicó desde otro equipo o desde la web), si
tu web de GitHub Pages responde, cómo acabaron las pruebas en GitHub y si la revisión de
seguridad encontraría algo. Pulsa una celda y abajo te dice qué pasa y qué hacer, con el enlace
para verlo; «Abrir» carga ese proyecto en el formulario. Solo mira: no cambia nada, ni en tus
carpetas (tampoco en su `.git`) ni en GitHub.

<p align="center">
  <img src="docs/capturas/10-torre-de-control.png" width="860"
       alt="Torre de control con cuatro proyectos: uno con un posible secreto y las pruebas en marcha, otro con su web respondiendo, otro con GitHub por delante y las pruebas fallando, y uno que nunca se ha publicado">
</p>

### 🚀🚀 Publicar varios proyectos a la vez

Una fila por carpeta, cada una a su repositorio de tu cuenta. Con tu token se crean en GitHub los
que falten (privados, si quieres) y cada proyecto puede llevar su TXT. Antes de tocar nada se
comprueba el lote entero: dos carpetas que apuntan al mismo repositorio, una dentro de otra,
nombres que GitHub no acepta… Si algo no cuadra, no se publica ninguno.

<p align="center">
  <img src="docs/capturas/05-publicar-varias-carpetas.png" width="640"
       alt="Publicar varios proyectos: la cuenta de GitHub arriba y una fila por proyecto con su carpeta, su repositorio y la casilla para unirlo en un .txt">
</p>

### 📦 Aplicar un zip como nueva versión

¿Te llegó el proyecto entero en un zip? Suéltalo en la ventana (o elígelo en «📦 Aplicar
zip…»). La aplicación reconoce de qué proyecto es, te enseña qué cambia en cada archivo, qué es
nuevo y qué ya no viene, y no toca lo que ignoras ni borra nada que no marques uno a uno. Al
aplicar guarda antes una copia exacta, y «🚀 Publicar ahora» lo sube con el mensaje de la
versión, sacado del README del zip.

<p align="center">
  <img src="docs/capturas/06-aplicar-zip.png" width="720"
       alt="Aplicar un zip como nueva versión: el zip, la carpeta propuesta, cuatro archivos que cambian y uno nuevo, cada uno con «Ver cambios», y el mensaje con el que se publicará">
</p>

### 📄 Consolidar a TXT y 📥 Aplicar TXT

El proyecto entero (el árbol y el contenido de cada archivo) en un solo archivo de texto, sin
límite de tamaño, listo para pasárselo a una IA: con los secretos tachados, solo lo que cambió
o solo las diferencias, y repartido en partes que quepan en su contexto. Lo que la IA te
devuelva se aplica de vuelta con «📥 Aplicar TXT», viendo antes cada línea que cambia.

<p align="center">
  <img src="docs/capturas/07-consolidar-a-txt.png" width="680"
       alt="Consolidar a TXT: el proyecto, el archivo de salida, las opciones para pasárselo a una IA y el resultado: 10 archivos, 17 KB, unos 4.762 tokens">
</p>

### ⏪ Versiones

Cada publicación deja una versión. Puedes volver a cualquiera: la carpeta se pone como estaba
entonces y, si publicas, GitHub también. Lo que tenías no se pierde, queda en una rama de
respaldo que nunca se publica.

<p align="center">
  <img src="docs/capturas/08-versiones.png" width="600"
       alt="Versiones publicadas, de la más reciente a la más antigua, con su fecha, su mensaje, cuántos archivos cambiaron y el botón «Restaurar»">
</p>

### 📊 Analizar proyecto

De qué está hecho un proyecto: lenguajes (59), líneas de código, comentario y en blanco, cuánto
es tuyo y cuánto generado o de terceros, archivos duplicados, los más grandes y, si es un
repositorio, quién ha trabajado, cuándo y qué archivos se tocan más. Todo en un informe HTML
autónomo, con tema claro y oscuro, que no se conecta a ningún sitio. En la captura, GitPush
Studio analizándose a sí mismo:

<p align="center">
  <img src="docs/capturas/09-informe-del-proyecto.png" width="760"
       alt="Informe HTML del análisis de GitPush Studio: 56.984 líneas de código propio, 15 % de comentarios, 224 archivos, y la composición por lenguajes">
</p>

### Y el resto

| Herramienta | Para qué sirve |
|---|---|
| ⬇⬆ Traer cambios de GitHub | Traer lo que cambió en GitHub: combinarlo con lo tuyo o dejar la carpeta igual que GitHub. Antes enseña qué pasaría en cada modo. |
| 🏷 Publicar versión | Una etiqueta y su Release en GitHub, con el zip del proyecto. |
| ⬇ Clonar repositorio | Bajar un repositorio a tu equipo. |
| ⬇⬇ Clonar perfil completo | Todos los repositorios de una cuenta: con git, o como instantánea `.tar.gz` (más rápida y ligera). |
| 🗂 Issues y PR a TXT | Toda la conversación de un repositorio (issues, pull requests, revisiones, comentarios, commits) en un TXT ordenado. |
| 🕵 Revisar historial | Secretos en todos los commits, no solo en lo que hay ahora: en cuál entró y si sigue ahí. |
| ❓ ¿Por qué no se sube? | La regla exacta que deja fuera un archivo, con el archivo y la línea donde está. |
| 🩺 Registro de diagnóstico | Lo que pasó por la consola, guardado y sin tokens, para entender un fallo después de cerrar. |
| 🌍 Publicar como web | Activar GitHub Pages en el repositorio. |
| 🌿 Ramas | Elegir a qué rama de GitHub publicar, o escribir una nueva (se crea al publicar). |
| 🤖 Auto-publicación | Vigilar la carpeta y publicar sola cuando dejas de guardar cambios; si la revisión encuentra algo, se pausa y te avisa. |

## Pensada para no perder nada

- **Copia exacta antes de pisar o borrar.** Traer cambios, restaurar una versión, recuperar un
  respaldo o aplicar un zip guardan antes, byte a byte, todo lo que van a pisar o borrar: en una
  rama de respaldo que no se publica (o en una copia aparte, si la carpeta aún no es un
  repositorio). Y antes de borrar un archivo se comprueba que lo que hay en el disco es lo que
  se guardó: si cambió entre medias, no se borra.
- **Nada sale sin que lo veas**: vista previa y revisión de seguridad en cada publicación.
- **Lo que no quieres publicar no deja rastro.** Lo que pones en «Archivos y carpetas a ignorar»
  va a la lista privada de git, no al `.gitignore`: en GitHub no aparece ni su nombre.
- **Nunca en el repositorio equivocado.** Si la carpeta ya publica en otro repositorio, pregunta
  antes de tocar nada.
- **Repositorios SHA-1 y SHA-256.** Si el repositorio de GitHub usa otro formato que el de tu
  carpeta, te lo explica y pregunta antes de convertir el de la carpeta: tus archivos no se
  tocan, el historial pasa entero y el repositorio anterior queda guardado.
- **Tu token, protegido.** Se guarda con el cifrado del sistema (DPAPI en Windows, el llavero en
  macOS, secret-tool en Linux; si no hay ninguno, te lo dice), nunca va en la línea de órdenes
  ni en `.git/config`, y solo se envía a github.com.
- **Todo se queda en tu equipo**: el análisis y su informe no se conectan a nada, y el registro
  de diagnóstico tapa los tokens y las contraseñas antes de escribir.

## Calidad

- **2482 pruebas automáticas** que se ejecutan con cada cambio en Windows y en Linux, con Python
  3.9 y con el más reciente, y con la configuración de git de un equipo recién instalado y con
  la de Git para Windows.
- Las pruebas de seguridad comparan una **foto completa de la carpeta y del remoto** antes y
  después de cada operación: nada cambia fuera de lo aprobado.
- **Pruebas de mutación**: el código que borra, sobrescribe o decide qué se publica se rompe a
  propósito, rotura a rotura, para comprobar que alguna prueba lo nota. De las 3689 roturas
  automáticas se detectan 3592; las 97 restantes no cambian nada (cada una con su motivo
  escrito) y ninguna pasa desapercibida. Las 439 escritas a mano, también detectadas.
- Esas zonas delicadas (27 archivos) se exigen **ejecutadas enteras** por las pruebas, y un
  fuzzing propio ataca todo lo que lee datos de fuera.

Cómo se ejecuta cada comprobación, en la [guía detallada](docs/GUIA.md#ejecutar-y-comprobar).

## Cómo está hecho

- **Python 3.9+ y su biblioteca estándar** para todo el núcleo: sin dependencias externas. La
  única librería de fuera es [customtkinter](https://github.com/TomSchimansky/CustomTkinter),
  para la interfaz.
- **Piezas pequeñas, cada una con su tarea**: el núcleo (`core/`) no sabe nada de ventanas y se
  puede usar entero desde la terminal o desde otro programa; la interfaz (`ui/`) solo compone
  ventanas y responde a los botones.
- **Algoritmos propios donde importaba**: diferencias línea a línea (Myers, con memoria lineal),
  los identificadores de git calculados en Python para verificar cada copia antes de borrar,
  lectura de archivos por lotes a un ritmo que se mide en vez de adivinarse, conexiones a GitHub
  que se ajustan solas a sus límites (como el control de congestión de TCP), listas de miles de
  archivos que solo dibujan las filas que se ven (sumas acumuladas y búsqueda binaria) y los
  gráficos SVG del informe, dibujados a mano.

```
gitpush_studio/
├── core/       la lógica: git, GitHub, copias, revisión de secretos, TXT, zip… (sin ventanas)
├── ui/         la ventana principal y cada herramienta
├── cli.py      lo mismo, desde la terminal
└── informe/    la plantilla del informe HTML
tests/          las pruebas
tools/          revisión estática, cobertura, mutaciones, rendimiento y los binarios
docs/           la guía detallada y las capturas
```

El mapa completo, archivo por archivo, está en la [guía detallada](docs/GUIA.md#mapa-del-código).

## Desde la terminal

Casi todo lo de la ventana funciona también sin ella:

```
python -m gitpush_studio.cli publish --profile web --profile api
python -m gitpush_studio.cli scan ./mi-app                     # revisión de seguridad
python -m gitpush_studio.cli pack ./mi-app --for-ai --redact   # el TXT para una IA
python -m gitpush_studio.cli apply-zip ./mi-app Descargas/mi-app_2.0.zip --dry-run --diff
python -m gitpush_studio.cli analyze ./mi-app --html informe.html
python -m gitpush_studio.cli versions ./mi-app
python -m gitpush_studio.cli tower                            # la torre de control
```

Todas las órdenes y sus opciones, en la [guía detallada](docs/GUIA.md#ejecutar-y-comprobar).

## Novedades de la 3.9.7

**Publicar en un repositorio de GitHub creado con SHA-256 ya funciona.** Desde diciembre de 2026
GitHub deja crear repositorios con SHA-256, otra forma de nombrar los commits, y git no puede
pasar commits entre un repositorio SHA-1 y uno SHA-256. La app tomaba ese fallo por «la rama aún
no existe», intentaba subir y acababa diciendo «alguien más subió algo mientras publicabas»,
que no era verdad. Ahora mira el formato de GitHub antes de tocar nada y, si no coincide con el
de la carpeta, te pregunta si convierte el de la carpeta: ningún archivo se toca, el historial
pasa entero (con otros identificadores) y el repositorio anterior queda guardado dentro de
`.git`; si algo falla, o se va la luz a mitad, todo vuelve a como estaba. Y un fallo al
consultar GitHub ya nunca se confunde con «la rama no existe»: se para antes del commit y dice
por qué. Lo de cada versión, en el [historial de cambios](CHANGELOG.md).

## Documentación

- [Guía detallada](docs/GUIA.md): qué garantiza cada operación y cómo funciona por dentro.
- [Historial de cambios](CHANGELOG.md): lo que cambió en cada versión, y por qué.
