# -*- coding: utf-8 -*-
"""Pruebas de mutación: ¿las pruebas detectan de verdad los fallos?

    python tools/mutaciones.py                    # el lote de seguridad
    python tools/mutaciones.py otro-lote.json
    python tools/mutaciones.py --trabajos 4       # cuatro a la vez
    python tools/mutaciones.py --comprobar        # solo mira que cada
                                                  # mutación siga aplicando

Una prueba que pasa no demuestra nada si también pasaría con el código
roto. Aquí se rompe el código A PROPÓSITO, un fragmento cada vez (por
ejemplo: quitar la comprobación que impide borrar un archivo que cambió
después de la copia), y se ejecutan las pruebas indicadas:

  · si fallan, la mutación está «detectada»: esa protección tiene una
    prueba que la defiende;
  · si siguen pasando, «sobrevive»: esa parte del código podría romperse
    sin que nadie se enterara. Cada superviviente es una prueba que falta.

El lote es una lista JSON de objetos {"file", "old", "new", "desc",
"tests"}: `old` tiene que aparecer EXACTAMENTE una vez en `file` (si no,
se informa como «no aplica»: el código cambió y la mutación hay que
rehacerla). `tests` son los argumentos para `python -m unittest`
(empezar por "-f" para parar en el primer fallo: mucho más rápido).

Este lote está escrito a mano: cada mutación es una protección concreta
que alguien pensó. `mutaciones_auto.py` hace lo contrario: rompe TODO lo
que hay en las zonas delicadas, sin que nadie tenga que acordarse.

Tu proyecto no se toca: cada trabajador rompe y prueba una COPIA en una
carpeta temporal (ver `copias.py`). Por eso se pueden ejecutar varias a
la vez, y un corte a mitad no deja nada roto.

Sale con código 1 si alguna mutación sobrevive o no aplica.
"""

import argparse
import json
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from consola import preparar_salida  # noqa: E402
from copias import RAIZ, Copia, Veredicto, procesadores  # noqa: E402

LOTE = Path(__file__).resolve().parent / "mutaciones_seguridad.json"
PRUEBAS = ["discover", "-s", "tests", "-t", "."]
Mutacion = Dict[str, object]


def cargar(lote: str) -> List[Mutacion]:
    """Las mutaciones de un lote."""
    datos = json.loads(Path(lote).read_text(encoding="utf-8"))
    if not isinstance(datos, list):
        raise SystemExit(f"{lote}: se esperaba una lista de mutaciones")
    return datos


def estado(mutacion: Mutacion) -> str:
    """«ok» si la mutación se puede aplicar; si no, por qué."""
    ruta = RAIZ / str(mutacion["file"])
    if not ruta.is_file():
        return "no existe el archivo"
    veces = ruta.read_text(encoding="utf-8").count(str(mutacion["old"]))
    if veces == 0:
        return "no aplica (el código cambió)"
    if veces > 1:
        return f"ambigua ({veces} apariciones)"
    return "ok"


def ejecutar(copia: Copia, mutacion: Mutacion, segundos: float) -> Veredicto:
    """Rompe el archivo en la copia, ejecuta las pruebas y lo restaura."""
    relativo = str(mutacion["file"])
    original = copia.leer(relativo).decode("utf-8")
    roto = original.replace(str(mutacion["old"]), str(mutacion["new"]))
    copia.mutar(relativo, roto.encode("utf-8"))
    try:
        pruebas = mutacion.get("tests") or PRUEBAS
        return copia.probar([str(p) for p in pruebas], segundos)
    finally:
        copia.restaurar()


def _trabajar(pendientes: "queue.Queue[Tuple[int, Mutacion]]",
              resultados: "queue.Queue[Tuple[int, bool]]",
              segundos: float) -> None:
    """Un trabajador: su copia, y mutaciones hasta que no queden."""
    copia = Copia()
    try:
        while True:
            try:
                indice, mutacion = pendientes.get_nowait()
            except queue.Empty:
                return
            veredicto = ejecutar(copia, mutacion, segundos)
            resultados.put((indice, veredicto.detectada))
    finally:
        copia.cerrar()


def probar_lote(lote: Sequence[Mutacion], trabajos: int, segundos: float
                ) -> Tuple[List[str], List[str]]:
    """Ejecuta el lote. Devuelve (las que sobreviven, las que no aplican)."""
    malas: List[str] = []
    vivas: List[str] = []
    pendientes: "queue.Queue[Tuple[int, Mutacion]]" = queue.Queue()
    for indice, mutacion in enumerate(lote, 1):
        motivo = estado(mutacion)
        if motivo == "ok":
            pendientes.put((indice, mutacion))
        else:
            print(f"[{indice}/{len(lote)}] ⚠ {motivo}: {mutacion['desc']}",
                  flush=True)
            malas.append(str(mutacion["desc"]))
    total = pendientes.qsize()
    resultados: "queue.Queue[Tuple[int, bool]]" = queue.Queue()
    hilos = [threading.Thread(target=_trabajar, daemon=True,
                              args=(pendientes, resultados, segundos))
             for _ in range(min(trabajos, max(1, total)))]
    for hilo in hilos:
        hilo.start()
    for _ in range(total):
        indice, detectada = resultados.get()
        descripcion = str(lote[indice - 1]["desc"])
        if detectada:
            print(f"[{indice}/{len(lote)}] ✔ detectada: {descripcion}",
                  flush=True)
        else:
            print(f"[{indice}/{len(lote)}] ✖ SOBREVIVE: {descripcion}",
                  flush=True)
            vivas.append(descripcion)
    for hilo in hilos:
        hilo.join()
    return vivas, malas


def comprobar(lote: Sequence[Mutacion]) -> List[str]:
    """Solo mira que cada mutación siga aplicando. Devuelve las que no."""
    malas: List[str] = []
    for indice, mutacion in enumerate(lote, 1):
        motivo = estado(mutacion)
        if motivo == "ok":
            print(f"[{indice}/{len(lote)}] aplica: {mutacion['desc']}",
                  flush=True)
        else:
            print(f"[{indice}/{len(lote)}] ⚠ {motivo}: {mutacion['desc']}",
                  flush=True)
            malas.append(str(mutacion["desc"]))
    return malas


def main(argv: Optional[Sequence[str]] = None) -> int:
    preparar_salida()
    analizador = argparse.ArgumentParser(
        description=(__doc__ or "").splitlines()[0])
    analizador.add_argument("lote", nargs="?", default=str(LOTE))
    analizador.add_argument("--comprobar", action="store_true",
                            help="solo comprobar que cada mutación aplica")
    analizador.add_argument("--timeout", type=int, default=900,
                            help="segundos máximos por mutación")
    analizador.add_argument("--trabajos", type=int, default=0,
                            help="mutaciones a la vez (por defecto, una "
                                 "por procesador)")
    opciones = analizador.parse_args(argv)
    lote = cargar(opciones.lote)
    if opciones.comprobar:
        malas = comprobar(lote)
        print(f"\n{len(lote) - len(malas)}/{len(lote)} aplican")
        return 1 if malas else 0
    inicio = time.time()
    vivas, malas = probar_lote(lote, procesadores(opciones.trabajos),
                               opciones.timeout)
    detectadas = len(lote) - len(malas) - len(vivas)
    print(f"\n{detectadas}/{len(lote)} detectadas en "
          f"{(time.time() - inicio) / 60:.1f} min")
    for descripcion in vivas:
        print(f"  sobrevive: {descripcion}")
    for descripcion in malas:
        print(f"  no aplica: {descripcion}")
    return 1 if (vivas or malas) else 0


if __name__ == "__main__":
    sys.exit(main())
