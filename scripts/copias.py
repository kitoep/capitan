#!/usr/bin/env python3
"""Las copias de trabajo (git worktree) de las actividades, con letrero (plugin capitan).

Cada actividad puede vivir en su propia copia. Una copia solo se puede borrar
sin riesgo cuando su trabajo ya está en la rama principal, y ese merge lo hace
el dueño DESPUÉS de que la sesión cerró. Por eso cada copia lleva un letrero,
que es el candado propio de git (`git worktree lock --reason …`):

  capitan: ocupada · ACT-0xx · <fecha>          una conversación trabaja ahí
  capitan: esperando merge · ACT-0xx · <fecha>  la actividad cerró su ciclo

`ciclo.py` lo pone solo: «ocupada» al marcar el paso 1 y «esperando merge» al
cerrar el 16. Git no deja borrar una copia con candado, así que ni este script
ni nadie la quita por accidente.

`copias.py quitar` (al arrancar /capitan:trabajar) quita SOLO las copias que
cumplen todo:
  - letrero «esperando merge»;
  - sin cambios sin guardar (`git status --porcelain` vacío);
  - sin commits fuera de la rama principal remota;
  - no es la copia principal del repo ni la copia donde corre.
Nunca fuerza: `git worktree remove` sin --force. Lo demás se queda y se lista
con su motivo. También borra la rama local ya mergeada (`git branch -d`).

Las copias sin letrero (de antes, o creadas a mano por otra conversación) no
se tocan. Para las viejas, el dueño corre una vez:
  copias.py quitar --sin-letrero              enseña cuáles quitaría
  copias.py quitar --sin-letrero --confirmo   las quita
y ahí, además, la rama tiene que haber tenido trabajo propio (su punta no es la
punta de la principal) y llevar al menos --horas (24) sin moverse.

Uso (desde el repo):
  copias.py ver
  copias.py letrero <ruta> ocupada|esperando [--clave ACT-0xx]
  copias.py quitar [--sin-letrero [--confirmo] [--horas N]]
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ciclo  # noqa: E402

PREFIJO = "capitan:"
ESTADOS = {"ocupada": "ocupada", "esperando": "esperando merge"}
LETRERO = re.compile(r"^capitan:\s*(ocupada|esperando merge)\b")


# ------------------------------------------------------------------- lectura
def copias(cwd: str) -> list[dict]:
    """Las copias del repo: ruta, rama, si es la principal, letrero y si falta la carpeta."""
    # -z: sin comillas ni escapes en el motivo del candado (lleva «·»).
    salida = ciclo.git(cwd, "worktree", "list", "--porcelain", "-z").stdout
    lista, actual = [], None
    for linea in salida.split("\0") + [""]:
        if not linea:
            if actual:
                lista.append(actual)
            actual = None
            continue
        campo, _, valor = linea.partition(" ")
        if campo == "worktree":
            actual = {"ruta": valor, "rama": None, "candado": None, "falta": False, "principal": not lista}
        elif actual is None:
            continue
        elif campo == "branch":
            actual["rama"] = valor.removeprefix("refs/heads/")
        elif campo == "locked":
            actual["candado"] = valor  # vacío si se bloqueó sin motivo
        elif campo == "prunable":
            actual["falta"] = True
    return lista


def letrero(copia: dict) -> str | None:
    """«ocupada», «esperando merge» o None (sin letrero de Capitán)."""
    m = LETRERO.match(copia.get("candado") or "")
    return m.group(1) if m else None


def _misma(a: str, b: str) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def donde_corre(cwd: str) -> str:
    return ciclo.raiz(cwd)


def tamano_kb(ruta: str) -> int:
    r = subprocess.run(["du", "-sk", ruta], capture_output=True, text=True)
    try:
        return int(r.stdout.split()[0])
    except (IndexError, ValueError):
        return 0


def legible(kb: int) -> str:
    return f"{kb / 1024 / 1024:.1f} GB" if kb >= 1024 * 1024 else f"{kb / 1024:.0f} MB"


# ------------------------------------------------------------------ letrero
def poner_letrero(cwd: str, ruta: str, estado: str, clave: str = "") -> str:
    """Pone (o cambia) el letrero de una copia. Devuelve el motivo que quedó."""
    if estado not in ESTADOS:
        raise ciclo.Rechazo(f"Letrero «{estado}»: usa ocupada o esperando.")
    copia = next((c for c in copias(cwd) if _misma(c["ruta"], ruta)), None)
    if copia is None:
        raise ciclo.Rechazo(f"{ruta} no es una copia de trabajo de este repo.")
    if copia["principal"]:
        raise ciclo.Rechazo("La copia principal del repo no lleva letrero: nunca se quita.")
    if copia["candado"] is not None and letrero(copia) is None:
        raise ciclo.Rechazo(f"{ruta} ya tiene un candado que no es de Capitán («{copia['candado']}»); no lo toco.")
    motivo = " · ".join(x for x in (f"{PREFIJO} {ESTADOS[estado]}", clave,
                                    ciclo.ahora().strftime("%Y-%m-%d %H:%M")) if x)
    if copia["candado"] is not None:
        ciclo.git(cwd, "worktree", "unlock", copia["ruta"])
    r = ciclo.git(cwd, "worktree", "lock", "--reason", motivo, copia["ruta"])
    if r.returncode:
        raise ciclo.Rechazo(f"git no puso el letrero: {r.stderr.strip()}")
    return motivo


def letrero_de_rama(cwd: str, rama: str, estado: str, clave: str = "") -> str | None:
    """El letrero para la copia que tiene esa rama. None si la rama vive en la copia principal
    o en ninguna (no hay copia que marcar)."""
    for c in copias(cwd):
        if c["rama"] == rama and not c["principal"]:
            poner_letrero(cwd, c["ruta"], estado, clave)
            return c["ruta"]
    return None


# ------------------------------------------------------------------- quitar
def _horas_quieta(ruta: str) -> float:
    """Horas desde el último movimiento del HEAD de la copia (su reflog); si no hay, la carpeta."""
    r = subprocess.run(["git", "-C", ruta, "log", "-g", "-1", "--format=%ct", "HEAD"],
                       capture_output=True, text=True)
    try:
        cuando = int(r.stdout.strip())
    except ValueError:
        cuando = os.path.getmtime(ruta)
    return (time.time() - cuando) / 3600


def motivo_para_quedarse(cwd: str, c: dict, base: str | None, aqui: str,
                         sin_letrero: bool = False, horas: float = 24) -> str | None:
    """None si la copia se puede quitar; si no, por qué se queda."""
    if c["principal"]:
        return "es la copia principal del repo"
    if _misma(c["ruta"], aqui):
        return "es la copia donde corre esta sesión"
    estado = letrero(c)
    if estado == "ocupada":
        return f"ocupada ({c['candado'].removeprefix(PREFIJO).strip()})"
    if estado is None:
        if not sin_letrero:
            return "sin letrero de Capitán" if c["candado"] is None else f"con candado ajeno («{c['candado']}»)"
        if c["candado"] is not None:
            return f"con candado ajeno («{c['candado']}»)"
    if not base:
        return "no encuentro la rama principal para comparar"
    if ciclo.git(c["ruta"], "status", "--porcelain").stdout.strip():
        return "tiene cambios sin guardar"
    fuera = ciclo.sale(c["ruta"], "rev-list", "--count", f"{base}..HEAD")
    if fuera != "0":
        return f"{fuera or '?'} commit(s) que no están en {base}"
    if estado is None:
        if ciclo.commit(c["ruta"], "HEAD") == ciclo.commit(cwd, base):
            return "su punta es la de la principal: puede ser una copia recién creada"
        quieta = _horas_quieta(c["ruta"])
        if quieta < horas:
            return f"se movió hace {quieta:.0f} h (menos de {horas:g} h)"
    return None


def quitar(cwd: str, sin_letrero: bool = False, confirmo: bool = True, horas: float = 24) -> dict:
    """Quita las copias que se pueden quitar. Con confirmo=False solo dice cuáles."""
    ciclo.git(cwd, "worktree", "prune")
    base = ciclo.principal(cwd)
    aqui = donde_corre(cwd)
    quitadas, quedan, kb_total = [], [], 0
    for c in copias(cwd):
        if c["falta"]:
            continue
        motivo = motivo_para_quedarse(cwd, c, base, aqui, sin_letrero, horas)
        if motivo:
            quedan.append((c, motivo))
            continue
        kb = tamano_kb(c["ruta"])
        if not confirmo:
            quitadas.append((c, kb))
            kb_total += kb
            continue
        antes = c["candado"]
        if antes is not None:
            ciclo.git(cwd, "worktree", "unlock", c["ruta"])
        r = ciclo.git(cwd, "worktree", "remove", c["ruta"])
        if r.returncode:
            if antes is not None:
                ciclo.git(cwd, "worktree", "lock", "--reason", antes, c["ruta"])
            quedan.append((c, f"git no la quitó: {r.stderr.strip()}"))
            continue
        if c["rama"]:
            b = ciclo.git(cwd, "branch", "-d", c["rama"])
            c["rama_borrada"] = b.returncode == 0
        quitadas.append((c, kb))
        kb_total += kb
    ciclo.git(cwd, "worktree", "prune")
    return {"quitadas": quitadas, "quedan": quedan, "kb": kb_total}


def informe(res: dict, confirmo: bool = True) -> str:
    n = len(res["quitadas"])
    verbo = "Quité" if confirmo else "Quitaría"
    lineas = [f"Copias de trabajo: {verbo.lower()} {n} ({legible(res['kb'])})."
              if n else "Copias de trabajo: ninguna para quitar."]
    for c, kb in res["quitadas"]:
        extra = "" if not confirmo or not c.get("rama") else (
            " · rama borrada" if c.get("rama_borrada") else " · la rama local se quedó (git no la dio por mergeada)")
        lineas.append(f"  - {c['ruta']} ({legible(kb)}){extra}")
    otras = [(c, m) for c, m in res["quedan"] if not c["principal"]]
    if otras:
        lineas.append("Siguen vivas:")
        lineas += [f"  - {c['ruta']}: {m}" for c, m in otras]
    if not confirmo and n:
        lineas.append("Nada se borró. Para quitarlas: copias.py quitar --sin-letrero --confirmo")
    return "\n".join(lineas)


# ---------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="copias.py", description="Las copias de trabajo, con letrero.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ver")
    lp = sub.add_parser("letrero")
    lp.add_argument("ruta")
    lp.add_argument("estado", choices=sorted(ESTADOS))
    lp.add_argument("--clave", default="")
    qp = sub.add_parser("quitar")
    qp.add_argument("--sin-letrero", action="store_true")
    qp.add_argument("--confirmo", action="store_true")
    qp.add_argument("--horas", type=float, default=24)
    a = ap.parse_args(argv)
    cwd = os.getcwd()
    try:
        if a.cmd == "ver":
            for c in copias(cwd):
                if c["principal"]:
                    continue
                print(f"{c['ruta']} · {c['rama'] or '(sin rama)'} · "
                      f"{c['candado'] if c['candado'] is not None else 'sin letrero'}")
        elif a.cmd == "letrero":
            print(poner_letrero(cwd, a.ruta, a.estado, a.clave))
        else:
            confirmo = a.confirmo or not a.sin_letrero
            print(informe(quitar(cwd, a.sin_letrero, confirmo, a.horas), confirmo))
    except ciclo.Rechazo as e:
        print(f"copias: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
