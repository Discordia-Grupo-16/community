# ADR-0002 (community): Reordenar la jerarquía de roles

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Decisores:** Milton (dueño de SCRUM-65), con Felipe como referente de `community`
- **Servicios afectados:** `community`; el CORS de `api-gateway`; la lista de roles de `web-app` y
  `mobile`
- **Historias:** SCRUM-65 (reordenar la jerarquía de roles), SCRUM-60 (crear rol), SCRUM-63 (rol
  por defecto)

> Este ADR **modifica en parte** al [ADR-0001](0001-posicion-de-los-roles-nuevos.md) de `community`:
> cambia dónde nace un rol nuevo (justo encima del rol por defecto, no del más bajo) y deja de
> descartar los roles por debajo del rol por defecto. El resto del ADR-0001 sigue vigente.

## Contexto

El ADR-0001 pedía revisarse cuando entrara SCRUM-65 ("Qué nos haría revisar esto"): hasta ahora el
único orden posible entre dos roles era el inverso al de creación, y el dueño no podía elegirlo.
SCRUM-65 agrega un modo "Reordenar" donde un administrador arrastra los roles y guarda el orden
completo de una vez.

La spec de SCRUM-65 trae dos decisiones que chocan con lo que daba por hecho el ADR-0001:

- **D9: el rol por defecto se mueve como cualquier otro**, y puede haber roles por debajo de él.
  El ADR-0001 (opción D) decía que un rol por debajo del rol por defecto "no sirve" porque no sube a
  nadie en la jerarquía. Sigue siendo cierto que no sube a nadie, pero tampoco rompe nada, y fijar
  el rol por defecto abajo chocaría con SCRUM-63, que deja marcar como defecto cualquier rol.
- **D10: si otro administrador cambió la lista mientras A tenía el modo abierto** (reordenó, creó
  o eliminó un rol), el guardado de A se rechaza y no cambia nada. La jerarquía decide quién puede
  expulsar o banear a quién, así que pisar en silencio el orden de otro puede deshacer la
  degradación de un rol.

Restricciones que aplican:

- `position` no sale de `community` salvo en el `RoleOut`. `chat` recibe bitmasks ya resueltos
  (ADR-0011), y el permiso efectivo es el OR de los roles: **el orden no cambia los permisos de
  nadie**, solo la jerarquía.
- Hay que evitar migraciones que choquen con otras ramas abiertas.
- La web corre en otro origen que el gateway, así que cualquier header nuevo pasa por CORS.

## Opciones consideradas para detectar que la lista cambió

### Opción A — El cliente manda en el cuerpo el orden que vio al abrir

- A favor: no toca el `GET` de roles ni el gateway. Distingue "ya está aplicado" de "cambió".
- En contra: inventa un mecanismo propio para algo que HTTP ya resuelve, y el cuerpo crece con una
  lista que solo sirve para comparar.

### Opción B — `ETag` en el `GET` de roles e `If-Match` en el reorden

- A favor: es el mecanismo estándar de HTTP para escrituras condicionales (`412 Precondition
  Failed`, RFC 9110). El cliente no tiene que guardar la lista vieja, solo un valor opaco.
- En contra: cambia el contrato del `GET` (suma el header `ETag`), el gateway tiene que dejar
  pasar `If-Match` y exponer `ETag` por CORS, y hay que decidir qué hacer cuando el reintento de un
  guardado que ya se aplicó llega con un `ETag` viejo.

### Opción C — Sin detección, como Discord: gana el último que guarda

- A favor: lo más simple.
- En contra: no cumple D10. Un orden guardado tarde pisa sin aviso el de otro administrador.

## Decisión

Elegimos la **opción B**.

**El reorden.** `PUT /servers/{serverId}/roles/order` recibe el orden **completo** de los roles,
del más bajo al más alto, con el `ETag` de la lista en `If-Match`. Si todo está bien, renumera las
posiciones como 0, 1, 2… en ese orden, en una sola transacción, y responde `200` con la lista y el
`ETag` nuevo. El orden de los chequeos está en el contrato (`community.yaml`, `reorderRoles`); los
puntos que no son obvios:

- **"Ya está en ese orden" responde `200` antes de mirar el `If-Match`**, sin cambiar nada y sin
  publicar. Si el primer guardado se aplicó y la respuesta se perdió, el reintento llega con un
  `ETag` viejo pero pide el orden que ya hay: tiene que terminar bien.
- **La jerarquía se chequea antes del `412` del `If-Match`.** Si a quien reordena le movieron su rol
  más alto mientras tenía el modo abierto, ve el mensaje de jerarquía, que le explica qué pasó, y
  no el genérico de "la lista cambió".
- **Sin `If-Match`, vacío o con `*`, responde `428`** (RFC 6585). `*` en HTTP significa "cualquier
  versión", y aceptarlo dejaría saltearse la detección.

**El `ETag`.** Es fuerte (`If-Match` exige comparación fuerte) y se calcula, no se guarda: un hash
de los ids de los roles en el orden `(position, id)`, entre comillas.

- Cambia al reordenar, crear o eliminar un rol.
- **No cambia al editar permisos, el nombre o el rol por defecto.** D10 habla solo de reordenar,
  crear o eliminar, y un `ETag` sobre todo el contenido rechazaría reórdenes por ediciones que no
  tocan el orden.
- `list_roles` desempata por `id`, así dos lecturas del mismo estado dan el mismo `ETag` aunque
  haya posiciones repetidas de datos viejos.

**Bloqueo.** El reorden y la creación de un rol toman el lock de la fila del servidor
(`ownership.lock_server`, el mismo de la transferencia de propiedad), y el reorden lee los roles
con `FOR UPDATE`. Bloquear solo los roles no alcanza: Postgres no bloquea una fila que todavía no
existe, así que un rol creado en el mismo instante podía quedar con la posición de otro. El lock de
Postgres serializa también entre instancias.

**El rol por defecto se mueve como cualquier otro** (D9). Puede quedar con roles por debajo.

**Un rol nuevo nace justo encima del rol por defecto**, y suben un lugar los que estaban por encima
de él. Los que quedaron por debajo del rol por defecto no se mueven. Sin rol por defecto, nace
encima del más bajo, como decía el ADR-0001.

## Consecuencias

**Positivas**

- El dueño (o quien tenga `MANAGE_ROLES`) elige el orden en vez de heredarlo.
- Nadie pisa en silencio el orden de otro administrador.
- Las posiciones quedan siempre distintas entre sí después de un reorden, sin índice único.
- Sin migración: no hay columnas, tablas ni índices nuevos.

**Negativas / costo que aceptamos**

- **El `ETag` no detecta ediciones de permisos ni de nombre.** Está escrito en el contrato; alguien
  que lo lea como "versión de la lista" puede esperar otra cosa.
- **El `GET` de roles responde con `Cache-Control: no-store`.** Un `ETag` que no cubre todo el
  contenido sería engañoso para un caché, así que la lista no se guarda en ninguno.
- **El gateway tiene que cambiar su CORS:** `If-Match` pasa a los headers que el navegador puede
  mandar y `ETag` a los que el JavaScript puede leer. Sin eso, la web no puede reordenar y mobile
  sí, que es fácil de no ver.
- Crear un rol pasa a tomar el lock del servidor: dos creaciones simultáneas en el mismo servidor
  se serializan.
- Un rol por debajo del rol por defecto sigue sin habilitar nada (lo que decía la opción D del
  ADR-0001). Se permite porque no rompe nada y porque fijar el rol por defecto abajo chocaría con
  SCRUM-63.

**Qué nos haría revisar esto**

Que haga falta avisar de otros cambios de la lista (crear rol, editar permisos) con el mismo
`ETag`: habría que pasar a una versión guardada en la base o a un `ETag` sobre todo el contenido.

## Referencias

- [ADR-0001](0001-posicion-de-los-roles-nuevos.md) de `community` — dónde nace un rol nuevo
- [ADR-0011](https://github.com/Discordia-Grupo-16/discordia-docs/blob/develop/adr/0011-roles-y-permisos-en-community.md) — roles y permisos, reglas 1 y 4
- `docs`: `arquitectura/contratos/community.yaml` (`listRoles`, `reorderRoles`, `createRole`) y
  `arquitectura/eventos.md` (`community.server.roles-reordered`)
- RFC 9110, `ETag`, `If-Match` y `412`: https://www.rfc-editor.org/rfc/rfc9110#name-if-match
- RFC 6585, `428 Precondition Required`: https://www.rfc-editor.org/rfc/rfc6585#section-3
