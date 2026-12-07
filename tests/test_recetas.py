"""mover_insumos: propuesta sin escribir, confirmación exigida por el código, UPDATE controlado."""

import json

import pytest

from agent.almacen import AlmacenMemoria
from agent.contexto import ContextoPerfil
from agent.tools import recetas
from agent.tools.recetas import EntradaMoverInsumos, mover_insumos
from agent.tools.reportes import ContextoTurno

# id: (nombre, habilitado, lote_produccion)
PRODUCTOS = {48: ("Pan Frances Original", True, 10), 60: ("Mix Pan Frances", True, 10),
             61: ("Mix con lote distinto", True, 20), 70: ("Viejo", False, 10)}
INSUMOS = {1: ("Harina", "GR"), 2: ("Levadura", "GR"), 3: ("Sal", "GR")}
# (id línea, producto, insumo, cantidad)
COSTOS = [(500, 48, 1, 1000.0), (501, 48, 2, 30.0), (502, 48, 3, 20.0), (600, 61, 3, 15.0)]


class Base:
    def __init__(self):
        self.costos = {r[0]: list(r) for r in COSTOS}

    def __call__(self, ctx, sql, params=None, max_filas=None):
        if "FROM public.costos_productos" in sql:
            filas = [[i, n, h, l] for i, (n, h, l) in PRODUCTOS.items() if i in params["ids"]]
        else:
            filas = sorted(([cid, ins, *INSUMOS[ins], cant] for cid, p, ins, cant in self.costos.values()
                            if p == params["p"]), key=lambda f: f[2])
        return {"columnas": [], "filas": filas, "total_filas": len(filas), "truncado": False}


class Escritura:
    def __init__(self, base):
        self.base, self.commits = base, 0

    def begin(self):
        motor = self

        class Tx:
            def __enter__(self):
                self.pendientes = []
                return self

            def execute(self, sql, params=None):
                if str(sql).startswith("UPDATE"):
                    f = motor.base.costos.get(params["id"])
                    ok = f is not None and f[1:] == [params["origen"], params["insumo"], params["cantidad"]]
                    if ok:
                        self.pendientes.append((params["id"], params["destino"]))
                    return type("R", (), {"first": lambda _s: (params["id"],) if ok else None})()
                return type("R", (), {"first": lambda _s: None})()

            def __exit__(self, tipo, *a):
                if tipo is None:
                    for cid, destino in self.pendientes:
                        motor.base.costos[cid][1] = destino
                    motor.commits += 1
                return False
        return Tx()


@pytest.fixture
def entorno(monkeypatch):
    base = Base()
    monkeypatch.setattr(recetas, "ejecutar", base)
    escritura = Escritura(base)
    auditoria = []
    almacen = AlmacenMemoria()
    conv = almacen.crear_conversacion("ana@example.com", "produccion", "x")
    ctx = ContextoPerfil(engine=None, tabla="public.costos_costos", auditor=lambda **r: auditoria.append(r))

    def tc(historia, con_escritura=True):
        return ContextoTurno(almacen, conv, "produccion", "Producción", "tu", historia, {}, frozenset(),
                             datos=ctx, escritura=(lambda: escritura) if con_escritura else None)
    return tc, base, escritura, auditoria


def entrada(origen=48, destino=60, insumos=None, codigo=None):
    return EntradaMoverInsumos(producto_origen_id=origen, producto_destino_id=destino, insumo_ids=insumos,
                               codigo_confirmacion=codigo)


def historia_con(propuesta: str, respuesta_usuario: str | None):
    h = [{"role": "user", "content": [{"type": "text", "text": "Mové los insumos"}]},
         {"role": "assistant", "content": [{"type": "tool_use", "id": "p1", "name": "mover_insumos", "input": {}}]},
         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p1", "content": propuesta}]},
         {"role": "assistant", "content": [{"type": "text", "text": "¿Confirmás?"}]}]
    if respuesta_usuario is not None:
        h.append({"role": "user", "content": [{"type": "text", "text": respuesta_usuario}]})
    return h


def test_propuesta_no_escribe(entorno):
    tc, base, escritura, _ = entorno
    r = json.loads(mover_insumos(tc([]), entrada()))
    assert r["estado"] == "propuesta" and len(r["insumos_a_mover"]) == 3
    assert r["quedan_en_origen"] == 0 and any("queda sin insumos" in a for a in r["avisos"])
    assert escritura.commits == 0 and all(f[1] == 48 for f in base.costos.values() if f[0] < 600)


def test_aplica_con_confirmacion(entorno):
    tc, base, escritura, auditoria = entorno
    propuesta = mover_insumos(tc([]), entrada(insumos=[1, 2]))
    codigo = json.loads(propuesta)["codigo_confirmacion"]
    r = json.loads(mover_insumos(tc(historia_con(propuesta, "Sí, dale")), entrada(insumos=[1, 2], codigo=codigo)))
    assert r["estado"] == "aplicado" and r["lineas_movidas"] == 2
    assert base.costos[500][1] == 60 and base.costos[501][1] == 60 and base.costos[502][1] == 48
    assert escritura.commits == 1 and auditoria[-1]["filas"] == 2 and auditoria[-1]["error"] is None


def test_sin_confirmacion_del_usuario_no_aplica(entorno):
    tc, base, escritura, _ = entorno
    propuesta = mover_insumos(tc([]), entrada())
    codigo = json.loads(propuesta)["codigo_confirmacion"]
    r = json.loads(mover_insumos(tc(historia_con(propuesta, None)), entrada(codigo=codigo)))
    assert "Falta la confirmación" in r["error"] and escritura.commits == 0
    r = json.loads(mover_insumos(tc(historia_con(propuesta, "sí")), entrada(codigo="ABCDEF12")))
    assert "no coinciden" in r["error"]


def test_codigo_de_otra_seleccion_no_aplica(entorno):
    tc, _, escritura, _ = entorno
    propuesta = mover_insumos(tc([]), entrada(insumos=[1]))
    codigo = json.loads(propuesta)["codigo_confirmacion"]
    r = json.loads(mover_insumos(tc(historia_con(propuesta, "sí")), entrada(insumos=[1, 2], codigo=codigo)))
    assert "no coinciden" in r["error"] and escritura.commits == 0


def test_linea_modificada_no_aplica_ninguna(entorno):
    tc, base, escritura, auditoria = entorno
    propuesta = mover_insumos(tc([]), entrada())
    codigo = json.loads(propuesta)["codigo_confirmacion"]
    # Otra persona cambia la cantidad de la sal entre la lectura y el UPDATE.
    original = recetas.ejecutar

    def leer_y_cambiar(*a, **k):
        r = original(*a, **k)
        if "costos_costos" in a[1] and a[2]["p"] == 48:
            base.costos[502][3] = 25.0
        return r
    recetas.ejecutar = leer_y_cambiar
    try:
        r = json.loads(mover_insumos(tc(historia_con(propuesta, "sí")), entrada(codigo=codigo)))
    finally:
        recetas.ejecutar = original
    assert "cambió desde la propuesta" in r["error"]
    assert escritura.commits == 0 and all(base.costos[i][1] == 48 for i in (500, 501, 502))
    assert auditoria[-1]["filas"] == 0


def test_validaciones(entorno):
    tc, *_ = entorno

    def error(**k):
        return json.loads(mover_insumos(tc([]), entrada(**k)))["error"]
    assert "mismo" in error(destino=48)
    assert "inexistentes" in error(destino=999)
    assert "deshabilitado" in error(destino=70)
    assert "no tiene insumos" in error(origen=60, destino=61)
    assert "no están en la receta" in error(insumos=[9])
    assert "repetidos" in error(insumos=[1, 1])
    assert "ya tiene estos insumos" in error(destino=61)


def test_aviso_lote_distinto(entorno):
    tc, *_ = entorno
    r = json.loads(mover_insumos(tc([]), entrada(destino=61, insumos=[1, 2])))
    assert r["estado"] == "propuesta" and any("lote_produccion" in a for a in r["avisos"])


def test_perfil_sin_escritura(entorno):
    tc, *_ = entorno
    r = json.loads(mover_insumos(tc([], con_escritura=False), entrada()))
    assert "no tiene permiso" in r["error"]


def test_entrada_valida():
    with pytest.raises(Exception):
        EntradaMoverInsumos(producto_origen_id=0, producto_destino_id=60)
    with pytest.raises(Exception):
        EntradaMoverInsumos(producto_origen_id=48, producto_destino_id=60, codigo_confirmacion="x' OR 1=1")
