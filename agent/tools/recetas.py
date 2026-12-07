"""
mover_insumos: pasa líneas de receta (costos_costos) de un producto a otro. El origen deja de tener esos
insumos y el destino los recibe con la misma cantidad por lote. Solo cambia costos_costos.producto_id.

Mismo flujo en dos pasos que cambiar_programacion, con la confirmación exigida por el código:
1. Sin codigo_confirmacion: valida, lee las recetas actuales y devuelve la propuesta con un código que
   depende de las líneas a mover y de los insumos que ya tiene el destino. No escribe nada.
2. Con codigo_confirmacion: solo aplica si el código coincide, si la propuesta está en esta conversación y
   si el usuario escribió un mensaje después de verla. El UPDATE comprueba que cada línea siga igual que
   en la propuesta (otro usuario o el backend pueden haberla cambiado); si alguna no, no aplica ninguna.

Escribe con el rol de escritura del perfil (sql/rol_produccion_escritura_recetas.sql): UPDATE solo de
costos_costos.producto_id.
"""

import hashlib
import json
import time

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from agent.tools.base import a_json, ejecutar
from agent.tools.programacion import _confirmada_en_el_chat

NOMBRE = "mover_insumos"
MAX_LINEAS = 200


class EntradaMoverInsumos(BaseModel):
    model_config = ConfigDict(extra="forbid")

    producto_origen_id: int = Field(ge=1, description="id de costos_productos del que salen los insumos")
    producto_destino_id: int = Field(ge=1, description="id de costos_productos que recibe los insumos")
    insumo_ids: list[int] | None = Field(
        None, min_length=1, max_length=MAX_LINEAS,
        description="ids de costos_insumos a mover. Omitilo para mover todos los insumos del origen")
    codigo_confirmacion: str | None = Field(
        None, pattern=r"^[A-F0-9]{8}$",
        description="Solo en la segunda llamada: el código que devolvió la propuesta, después de que el "
                    "usuario la confirmó en el chat")


DESCRIPCION = f"""Mueve insumos de la receta (costos_costos) de un producto a otro: el origen deja de tenerlos
y el destino los recibe con la misma cantidad por lote. No crea ni borra insumos, no cambia cantidades y no
toca la receta del grafo de procesos (procesos_proceso_linea).

Siempre en dos pasos:
1. Llamala sin codigo_confirmacion: no escribe nada, valida y devuelve la propuesta (insumos, cantidades,
   receta resultante y avisos) con un codigo_confirmacion. Mostrale la tabla completa y los avisos al
   usuario y preguntale si confirma. Terminá tu respuesta ahí.
2. Solo si el usuario responde que confirma, llamala de nuevo con exactamente los mismos datos y el
   codigo_confirmacion. Si pide ajustes, volvé al paso 1.

Falla si el destino ya tiene alguno de esos insumos (habría dos líneas del mismo insumo): en ese caso
explicale al usuario cuáles son. Máximo {MAX_LINEAS} líneas por llamada."""


def _error(mensaje: str, **extra) -> str:
    return a_json({"error": mensaje, **extra})


def _codigo(origen: int, destino: int, lineas: list[dict], insumos_destino: list[int]) -> str:
    base = [origen, destino, sorted([l["costo_id"], l["insumo_id"], str(l["cantidad"])] for l in lineas),
            sorted(insumos_destino)]
    return hashlib.sha256(json.dumps(base).encode()).hexdigest()[:8].upper()


def _receta(ctx, producto_id: int) -> list[dict]:
    filas = ejecutar(
        ctx, "SELECT c.id, c.insumo_id, i.nombre, i.unidad_medida, c.cantidad "
             "FROM public.costos_costos c JOIN public.costos_insumos i ON i.id = c.insumo_id "
             "WHERE c.producto_id = :p ORDER BY i.nombre", {"p": producto_id}, max_filas=1000)["filas"]
    return [{"costo_id": cid, "insumo_id": iid, "insumo": nombre, "unidad": unidad, "cantidad": cantidad}
            for cid, iid, nombre, unidad, cantidad in filas]


def mover_insumos(tc, entrada: EntradaMoverInsumos) -> str:
    ctx = tc.datos
    if ctx is None or tc.escritura is None:
        return _error("Este perfil no tiene permiso para modificar recetas.")
    origen, destino = entrada.producto_origen_id, entrada.producto_destino_id
    if origen == destino:
        return _error("El producto de origen y el de destino son el mismo.")
    if entrada.insumo_ids is not None and len(set(entrada.insumo_ids)) != len(entrada.insumo_ids):
        return _error("Hay insumos repetidos en insumo_ids.")

    productos = {pid: {"nombre": n, "habilitado": h, "lote": lote} for pid, n, h, lote in ejecutar(
        ctx, "SELECT id, nombre, habilitado, lote_produccion FROM public.costos_productos WHERE id = ANY(:ids)",
        {"ids": [origen, destino]}, max_filas=2)["filas"]}
    desconocidos = [p for p in (origen, destino) if p not in productos]
    if desconocidos:
        return _error(f"Productos inexistentes en costos_productos: {desconocidos}.")
    if not productos[destino]["habilitado"]:
        return _error(f"El producto destino {destino} {productos[destino]['nombre']} está deshabilitado.")

    receta_origen, receta_destino = _receta(ctx, origen), _receta(ctx, destino)
    if not receta_origen:
        return _error(f"{productos[origen]['nombre']} no tiene insumos en costos_costos.")
    if entrada.insumo_ids is None:
        lineas = receta_origen
    else:
        en_origen = {l["insumo_id"] for l in receta_origen}
        faltan = [i for i in entrada.insumo_ids if i not in en_origen]
        if faltan:
            return _error(f"Insumos que no están en la receta de {productos[origen]['nombre']}: {faltan}.",
                          receta_origen=receta_origen)
        lineas = [l for l in receta_origen if l["insumo_id"] in set(entrada.insumo_ids)]
    if len(lineas) > MAX_LINEAS:
        return _error(f"Son {len(lineas)} líneas; el máximo por llamada es {MAX_LINEAS}.")
    if len({l["insumo_id"] for l in lineas}) != len(lineas):
        return _error(f"La receta de {productos[origen]['nombre']} tiene el mismo insumo en más de una línea: "
                      "revisala desde la app de costos antes de moverla.")

    insumos_destino = [l["insumo_id"] for l in receta_destino]
    choques = [l for l in lineas if l["insumo_id"] in set(insumos_destino)]
    if choques:
        return _error(f"{productos[destino]['nombre']} ya tiene estos insumos, y moverlos dejaría líneas "
                      "duplicadas: " + ", ".join(f"{l['insumo_id']} {l['insumo']}" for l in choques)
                      + ". Excluilos con insumo_ids o unificalos desde la app de costos.",
                      receta_destino=receta_destino)

    avisos = []
    lote_o, lote_d = productos[origen]["lote"], productos[destino]["lote"]
    if lote_o != lote_d:
        avisos.append(f"Las cantidades son por lote: el origen tiene lote_produccion {lote_o} y el destino "
                      f"{lote_d}. Se mueven sin convertir, así que cambia el costo unitario del destino.")
    if not productos[origen]["habilitado"]:
        avisos.append(f"El producto origen {productos[origen]['nombre']} está deshabilitado.")
    if len(lineas) == len(receta_origen):
        avisos.append(f"{productos[origen]['nombre']} queda sin insumos en costos_costos (costo de materia prima 0).")

    codigo = _codigo(origen, destino, lineas, insumos_destino)
    columnas = ["insumo_id", "insumo", "cantidad", "unidad"]
    resumen = {
        "origen": {"id": origen, "nombre": productos[origen]["nombre"], "lote_produccion": lote_o},
        "destino": {"id": destino, "nombre": productos[destino]["nombre"], "lote_produccion": lote_d},
        "columnas": columnas, "insumos_a_mover": [[l[c] for c in columnas] for l in lineas],
        "quedan_en_origen": len(receta_origen) - len(lineas),
        "insumos_destino_despues": len(receta_destino) + len(lineas), "avisos": avisos}

    if entrada.codigo_confirmacion is None:
        return a_json({
            "estado": "propuesta", "codigo_confirmacion": codigo, **resumen,
            "instruccion": "No se escribió nada. Mostrale esta tabla completa y los avisos al usuario y "
                           "preguntale si confirma. Terminá la respuesta ahí. Solo si confirma, volvé a llamar "
                           "con los mismos datos y este codigo_confirmacion."})

    if entrada.codigo_confirmacion != codigo:
        return _error("Las recetas no coinciden con la propuesta confirmada (puede haberlas modificado otra "
                      "persona). Volvé a llamar sin codigo_confirmacion para armar una propuesta nueva.")
    if not _confirmada_en_el_chat(tc.historia, codigo):
        return _error("Falta la confirmación del usuario: mostrale la propuesta, esperá que responda y recién "
                      "después llamá con codigo_confirmacion.")

    sql = ("UPDATE public.costos_costos SET producto_id = :destino "
           "WHERE id = :id AND producto_id = :origen AND insumo_id = :insumo AND cantidad = :cantidad RETURNING id")
    parametros = {"usuario": tc.conversacion.usuario, "conversacion": tc.conversacion.id, "codigo": codigo,
                  "origen": origen, "destino": destino,
                  "lineas": [{"id": l["costo_id"], "insumo_id": l["insumo_id"], "cantidad": l["cantidad"]}
                             for l in lineas]}
    inicio = time.monotonic()
    try:
        with tc.escritura().begin() as conn:
            conn.execute(text(f"SET LOCAL statement_timeout = {int(ctx.timeout_sql_seg) * 1000}"))
            for l in lineas:
                ok = conn.execute(text(sql), {"destino": destino, "id": l["costo_id"], "origen": origen,
                                              "insumo": l["insumo_id"], "cantidad": l["cantidad"]}).first()
                if ok is None:
                    raise _LineaModificada(l["insumo"])
    except _LineaModificada as e:
        ctx.auditar(sql=sql, parametros=parametros, duracion_ms=_ms(inicio), filas=0, error=f"línea modificada: {e}")
        return _error(f"La línea de {e} cambió desde la propuesta: no se movió ningún insumo. Volvé a proponer.")
    except Exception as e:
        ctx.auditar(sql=sql, parametros=parametros, duracion_ms=_ms(inicio), filas=0, error=str(e)[:500])
        raise
    ctx.auditar(sql=sql, parametros=parametros, duracion_ms=_ms(inicio), filas=len(lineas), error=None)
    return a_json({"estado": "aplicado", "lineas_movidas": len(lineas), **resumen,
                   "mensaje": "Receta actualizada en costos_costos. El backend ya calcula el costo con la receta nueva."})


class _LineaModificada(Exception):
    pass


def _ms(inicio: float) -> int:
    return int((time.monotonic() - inicio) * 1000)
