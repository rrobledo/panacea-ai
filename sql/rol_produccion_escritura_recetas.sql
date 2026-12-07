-- Permiso de mover_insumos sobre el rol de escritura del perfil produccion (creado en
-- sql/rol_produccion_escritura.sql). Ejecutar como administrador, después de ese script.
-- No hace falta otra variable: usa la misma DB_URL_PRODUCCION_ESCRITURA.
--
-- Solo puede cambiar a qué producto pertenece una línea de receta (costos_costos.producto_id):
-- no puede insertar ni borrar líneas, ni cambiar insumo o cantidad.
-- Cada cambio queda en app.auditoria_sql con el usuario, la conversación y las líneas movidas.

GRANT SELECT (id, producto_id, insumo_id, cantidad) ON public.costos_costos TO agente_produccion_rw;
GRANT UPDATE (producto_id) ON public.costos_costos TO agente_produccion_rw;
