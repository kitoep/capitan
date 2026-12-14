"""Pruebas de las copias de trabajo con letrero (scripts/copias.py), con git y worktrees de verdad:
    python3 -m unittest discover -s tests
"""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest

from repo_actividad import CLAVE, RAMA, SCRIPTS, RepoActividad, sh

sys.path.insert(0, SCRIPTS)
import copias  # noqa: E402


class Copias(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.repo)
        sh(self.repo, "git", "init", "-q", "-b", "main")
        sh(self.repo, "git", "config", "user.email", "prueba@example.com")
        sh(self.repo, "git", "config", "user.name", "prueba")
        self.escribir(self.repo, "app/base.py", "x = 1\n")
        self.commit(self.repo, "base")

    def tearDown(self):
        self.tmp.cleanup()

    # --- ayudas ---
    def escribir(self, d, ruta, texto):
        completa = os.path.join(d, ruta)
        os.makedirs(os.path.dirname(completa), exist_ok=True)
        with open(completa, "w", encoding="utf-8") as f:
            f.write(texto)

    def commit(self, d, msg):
        sh(d, "git", "add", "-A")
        sh(d, "git", "commit", "-q", "-m", msg)

    def copia(self, nombre, con_trabajo=True, mergeada=True):
        """Una copia con su rama; con trabajo propio, y ese trabajo mergeado a main si se pide."""
        ruta = os.path.join(self.tmp.name, nombre)
        sh(self.repo, "git", "worktree", "add", "-q", "-b", nombre, ruta)
        if con_trabajo:
            self.escribir(ruta, f"app/{nombre}.py", "y = 2\n")
            self.commit(ruta, f"feat: {nombre}")
            if mergeada:
                sh(self.repo, "git", "merge", "-q", "--no-ff", "-m", f"Merge {nombre}", nombre)
        return ruta

    def quitar(self, **kw):
        return copias.quitar(self.repo, **kw)

    def rutas(self, res, cual):
        return [os.path.realpath(x[0]["ruta"]) for x in res[cual]]

    def existe_rama(self, rama):
        return subprocess.run(["git", "rev-parse", "--verify", "--quiet", rama], cwd=self.repo,
                              capture_output=True).returncode == 0

    # --- el letrero ---
    def test_el_letrero_es_el_candado_de_git(self):
        ruta = self.copia("act-001")
        copias.poner_letrero(self.repo, ruta, "ocupada", "ACT-001")
        c = next(c for c in copias.copias(self.repo) if c["rama"] == "act-001")
        self.assertEqual(copias.letrero(c), "ocupada")
        self.assertIn("ACT-001", c["candado"])
        r = subprocess.run(["git", "worktree", "remove", ruta], cwd=self.repo, capture_output=True)
        self.assertNotEqual(r.returncode, 0, "git debió negarse a quitar una copia con candado")
        copias.poner_letrero(self.repo, ruta, "esperando", "ACT-001")
        c = next(c for c in copias.copias(self.repo) if c["rama"] == "act-001")
        self.assertEqual(copias.letrero(c), "esperando merge")

    def test_no_pisa_un_candado_ajeno(self):
        ruta = self.copia("act-002")
        sh(self.repo, "git", "worktree", "lock", "--reason", "la uso yo", ruta)
        with self.assertRaises(copias.ciclo.Rechazo):
            copias.poner_letrero(self.repo, ruta, "esperando")

    def test_la_copia_principal_no_lleva_letrero(self):
        with self.assertRaises(copias.ciclo.Rechazo):
            copias.poner_letrero(self.repo, self.repo, "esperando")

    # --- quitar ---
    def test_quita_la_que_espera_merge_ya_mergeada_y_su_rama(self):
        ruta = self.copia("act-003")
        copias.poner_letrero(self.repo, ruta, "esperando", "ACT-003")
        res = self.quitar()
        self.assertEqual(self.rutas(res, "quitadas"), [os.path.realpath(ruta)])
        self.assertFalse(os.path.exists(ruta))
        self.assertFalse(self.existe_rama("act-003"))
        self.assertIn("quité 1", copias.informe(res))

    def test_ocupada_no_se_toca(self):
        ruta = self.copia("act-004")
        copias.poner_letrero(self.repo, ruta, "ocupada", "ACT-004")
        res = self.quitar()
        self.assertTrue(os.path.exists(ruta))
        self.assertIn("ocupada", dict((os.path.realpath(c["ruta"]), m) for c, m in res["quedan"])[os.path.realpath(ruta)])

    def test_esperando_sin_merge_se_queda_con_su_letrero(self):
        ruta = self.copia("act-005", mergeada=False)
        copias.poner_letrero(self.repo, ruta, "esperando", "ACT-005")
        res = self.quitar()
        self.assertTrue(os.path.exists(ruta))
        self.assertIn("commit", copias.informe(res))
        c = next(c for c in copias.copias(self.repo) if c["rama"] == "act-005")
        self.assertEqual(copias.letrero(c), "esperando merge")

    def test_cambios_sin_guardar_la_salvan(self):
        ruta = self.copia("act-006")
        copias.poner_letrero(self.repo, ruta, "esperando", "ACT-006")
        self.escribir(ruta, "nota-sin-guardar.txt", "ojo\n")
        res = self.quitar()
        self.assertTrue(os.path.exists(ruta))
        self.assertIn("cambios sin guardar", copias.informe(res))

    def test_nunca_quita_la_copia_donde_corre(self):
        ruta = self.copia("act-007")
        copias.poner_letrero(self.repo, ruta, "esperando", "ACT-007")
        res = copias.quitar(ruta)
        self.assertTrue(os.path.exists(ruta))
        self.assertIn("donde corre", copias.informe(res))

    def test_sin_letrero_no_se_toca_por_omision(self):
        ruta = self.copia("act-008")
        res = self.quitar()
        self.assertTrue(os.path.exists(ruta))
        self.assertIn("sin letrero", copias.informe(res))

    # --- las viejas, a mano ---
    def test_sin_letrero_primero_ensena_y_luego_quita(self):
        vieja = self.copia("act-009")
        nueva = self.copia("act-010", con_trabajo=False)  # recién creada, desde la principal
        res = self.quitar(sin_letrero=True, confirmo=False, horas=0)
        self.assertEqual(self.rutas(res, "quitadas"), [os.path.realpath(vieja)])
        self.assertTrue(os.path.exists(vieja), "sin --confirmo no se borra nada")
        self.assertIn("Nada se borró", copias.informe(res, confirmo=False))
        res = self.quitar(sin_letrero=True, confirmo=True, horas=0)
        self.assertFalse(os.path.exists(vieja))
        self.assertTrue(os.path.exists(nueva))
        self.assertIn("recién creada", copias.informe(res))

    def test_sin_letrero_respeta_las_horas(self):
        ruta = self.copia("act-011")
        res = self.quitar(sin_letrero=True, confirmo=True, horas=24)
        self.assertTrue(os.path.exists(ruta))
        self.assertIn("se movió hace", copias.informe(res))

    def test_cli(self):
        ruta = self.copia("act-012")
        corre = lambda *a: subprocess.run([sys.executable, os.path.join(SCRIPTS, "copias.py"), *a],  # noqa: E731
                                          cwd=self.repo, capture_output=True, text=True, encoding="utf-8")
        r = corre("letrero", ruta, "esperando", "--clave", "ACT-012")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("esperando merge", corre("ver").stdout)
        r = corre("quitar")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("quité 1", r.stdout)
        self.assertFalse(os.path.exists(ruta))


class LetreroDesdeElCiclo(unittest.TestCase):
    """ciclo.py pone el letrero solo: «ocupada» en el paso 1, «esperando merge» al cerrar el 16."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        carpeta = os.path.join(self.tmp.name, "repo")
        os.makedirs(carpeta)
        self.r = RepoActividad(carpeta)
        sh(self.r.dir, "git", "checkout", "-q", "main")
        self.copia = os.path.join(self.tmp.name, "copia-act-001")
        sh(self.r.dir, "git", "worktree", "add", "-q", self.copia, RAMA)
        self.assertEqual(self.r.ciclo("crear", CLAVE).returncode, 0)

    def tearDown(self):
        self.tmp.cleanup()

    def estado(self):
        c = next(c for c in copias.copias(self.r.dir) if c["rama"] == RAMA)
        return copias.letrero(c)

    def test_paso_1_la_marca_ocupada(self):
        r = self.r.ciclo("paso", CLAVE, "1", "--hecho", f"rama {RAMA}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ocupada", r.stdout)
        self.assertEqual(self.estado(), "ocupada")

    def test_sin_copia_no_pasa_nada(self):
        sh(self.r.dir, "git", "worktree", "remove", self.copia)
        r = self.r.ciclo("paso", CLAVE, "1", "--hecho", f"rama {RAMA}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("letrero", r.stdout)
        self.assertNotIn("Aviso", r.stdout)

    def test_el_16_la_deja_esperando_merge(self):
        c = copias.ciclo.leer(self.r.dir, CLAVE)
        for p in c["pasos"]:
            if p["n"] < 16:
                p.update(estado="hecha", nota="x", dato={"rama": RAMA} if p["n"] == 1 else {})
        copias.ciclo.escribir(copias.ciclo.ruta_viva(self.r.dir, CLAVE), c)
        copias.poner_letrero(self.r.dir, self.copia, "ocupada", CLAVE)
        p16 = copias.ciclo.paso_de(c, 16)
        p16.update(estado="hecha", nota="x")
        with contextlib.redirect_stdout(io.StringIO()):
            copias.ciclo.letrero_de_copia(self.r.dir, c, p16)
        self.assertEqual(self.estado(), "esperando merge")


if __name__ == "__main__":
    unittest.main()
