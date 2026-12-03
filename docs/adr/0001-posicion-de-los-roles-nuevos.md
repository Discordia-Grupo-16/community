# ADR-0001 (community): Un rol nuevo nace abajo de la jerarquía

- **Estado:** Aceptado. Modificado parcialmente por el [ADR-0002](0002-reordenar-la-jerarquia-de-roles.md) (dónde nace un rol y roles por debajo del rol por defecto)
- **Fecha:** 2026-10-21
- **Decisores:** Persona 2 (dueña de Roles y Permisos en el CP2) lo propone en la review de
  community#16; Felipe lo decide como referente de `community`
- **Servicios afectados:** `community`, y la lista de roles de `web-app` y `mobile`
- **Historias:** SCRUM-60 (crear rol), SCRUM-61, SCRUM-62, SCRUM-63, SCRUM-65 (reordenar, no existe)

> Este ADR **no modifica** al [ADR-0011](https://github.com/Discordia-Grupo-16/discordia-docs/blob/develop/adr/0011-roles-y-permisos-en-community.md)
> del repo de documentación: lo completa. La regla 4 de ese ADR dice que la jerarquía sale de
> `position`, pero no dice de dónde sale la `position` de un rol recién creado. Esto decide eso.

## Contexto

La regla 4 del ADR-0011 define la jerarquía: para expulsar, banear o editarle los roles a un
miembro hay que estar **estrictamente por encima** suyo, y lo mismo para dar, quitar o editar un
rol. El insumo de esa comparación es la columna `roles.position`.

Hasta ahora `create_role` le daba al rol nuevo `position = <cantidad de roles del servidor>`. O
sea: **cada rol nuevo nacía por encima de todos los anteriores.** Y no hay endpoint para
reordenar — eso es SCRUM-65, una historia optativa que no entró en el CP2.

La consecuencia no es teórica. Se encontró probando SCRUM-62 contra la API:

1. El dueño crea un rol "Moderador" con `MANAGE_ROLES` y se lo da a A.
2. El dueño crea después un rol "Escritor" con solo `SEND_MESSAGES` y se lo da a B.
3. **A no puede editar el rol de B ni moderarlo**, aunque tenga más permisos: "Escritor" se creó
   después, así que está por encima.

El efecto práctico es que **el orden en que se crearon los roles decide quién manda, para
siempre**. Combinado con el otro cambio que pidió la misma review —que nadie pueda conceder
`ADMINISTRATOR` sin tenerlo—, la función de moderar roles queda difícil de usar: casi cualquier
cosa termina en 403 y el mensaje no explica que la causa es el orden de creación.

Restricciones que aplican:

- **SCRUM-65 (reordenar roles) no está en el alcance del CP2.** El plan del sprint no le da puntos
  a nadie, y el congelamiento es el 21/10.
- `position` **nunca sale de `community`** salvo en el `RoleOut` que consume el front. `chat` recibe
  bitmasks ya resueltos (ADR-0011), así que la jerarquía no cruza el bus y esta decisión no toca Go.
- El rol por defecto (`everyone`, SCRUM-63) **lo tiene todo el mundo**, incluido el dueño, y se crea
  junto con el servidor en la posición 0.

## Opciones consideradas

### Opción A — Un rol nuevo nace abajo, justo encima del más bajo del servidor

- A favor: es lo que hace Discord, así que coincide con lo que la gente espera. Cierra el agujero
  sin agregar endpoints ni alcance. Un rol recién creado nunca puede, por el solo hecho de ser
  nuevo, bloquear a uno que ya existía.
- En contra: crear un rol escribe también en los demás roles del servidor, porque hay que
  empujarlos un lugar para arriba. Y el orden sigue siendo implícito: no se puede elegir, solo
  heredar.

### Opción B — Traer SCRUM-65 (endpoint para reordenar) al CP2

- A favor: resuelve el problema de raíz. El dueño decide el orden en vez de heredarlo, que es lo
  que termina haciendo falta igual.
- En contra: es alcance nuevo en la última semana del checkpoint, con pantalla propia en las dos
  plataformas (arrastrar y soltar, o botones de subir y bajar) y una historia que nadie tiene
  asignada. Y **no reemplaza a la opción A**: incluso con reordenar, que el rol nuevo nazca arriba
  obliga a corregirlo a mano cada vez.

### Opción C — Dejarlo como estaba y documentarlo como limitación conocida

- A favor: cero código.
- En contra: la limitación no es "incompleto", es **contraintuitivo**. Un dueño que crea los roles
  en el orden natural —primero el de administrador, después los de abajo— se queda con la jerarquía
  invertida y sin forma de arreglarla.

### Opción D — Que el rol nuevo quede por debajo de todos, incluido el rol por defecto

- A favor: "abajo" en su sentido más literal, sin tener que empujar a nadie.
- En contra: **no sirve.** Todos los miembros tienen el rol por defecto, así que todos están a la
  altura de ese piso. Un rol por debajo no sube a nadie en la jerarquía, y como la regla 4 pide
  estar *estrictamente* por encima, nadie podría usarlo para moderar a nadie. Es la razón por la
  que Discord deja `@everyone` clavado en el fondo.

## Decisión

Elegimos la **opción A**: un rol nuevo nace **justo encima del rol más bajo del servidor**, y todos
los que estaban encima suben un lugar.

El criterio que desempató no fue parecerse a Discord, sino el costo de equivocarse. Con la opción A
un error de orden se arregla creando el rol de nuevo; con la C no se arregla de ninguna manera
hasta que exista SCRUM-65. Y la B no se puede terminar bien en los días que quedan.

Se eligió "encima del más bajo" y no "en la posición 0" por lo que dice la opción D: el piso lo
ocupa el rol que tiene todo el mundo, y meterse por debajo de él no habilita nada.

Las posiciones quedan **distintas entre sí**. Un empate no es un estado inocente: la regla 4 pide
estar estrictamente por encima, así que dos roles en la misma posición no pueden actuar uno sobre
el otro y eso no se ve en ninguna pantalla.

## Consecuencias

**Positivas**

- El orden de creación ya no decide quién manda. El rol más viejo es el más alto, que es el orden
  en el que un dueño crea los roles naturalmente: primero el de más poder.
- Un rol nuevo nace sin permisos *y* abajo: crearlo no es una forma indirecta de conceder nada ni
  de bloquear a nadie.
- No agrega endpoints, no toca el contrato OpenAPI más que en la descripción, y no toca `chat`.

**Negativas / costo que aceptamos**

- Crear un rol hace un `UPDATE` sobre los demás roles del servidor. Son unidades por servidor, así
  que el costo es irrelevante, pero deja de ser una operación que toca una sola fila.
- **Un cliente que tenga la lista de roles cargada queda con las posiciones viejas** después de que
  alguien cree un rol. El front resuelve esto releyendo la lista al crear, en vez de insertar el rol
  nuevo en el arreglo local.
- Los roles de los servidores **que ya existen conservan sus posiciones**. No hay forma de adivinar
  qué orden quiso el dueño, así que la regla vale desde acá en adelante y no se reescribe el pasado.
- El dueño sigue sin poder **elegir** el orden. Esta decisión solo elige un default que no sorprende.

**Qué queda pendiente por esta decisión**

- **SCRUM-65, reordenar roles.** Es lo que cierra el tema de verdad. Hasta entonces, el único orden
  posible es el inverso al de creación.
- `PUT /roles/{id}/default` permite marcar como rol por defecto **cualquier** rol, no solo el más
  bajo. Si se marca uno alto, todos los miembros pasan a estar a esa altura y la jerarquía se aplana
  para todos menos el dueño. No lo cambia este ADR —el endpoint ya pide jerarquía para marcarlo—
  pero es el siguiente agujero de la misma familia y conviene mirarlo con SCRUM-65.

**Qué nos haría revisar esto**

Que entre SCRUM-65. Con un endpoint para reordenar, dónde nace un rol pasa a ser una comodidad y no
una decisión estructural, y puede discutirse de nuevo (por ejemplo, nacer arriba y que el dueño lo
baje).

## Referencias

- [ADR-0011](https://github.com/Discordia-Grupo-16/discordia-docs/blob/develop/adr/0011-roles-y-permisos-en-community.md) — Roles y permisos en `community`, regla 4 (jerarquía por `position`)
- `app/routers/roles.py`, `_make_room_at_the_bottom`
- `tests/test_role_permissions.py::test_a_manager_can_edit_a_role_created_after_its_own` — el caso
  de la sección Contexto, fijado como test
- community#16 (SCRUM-61, 62 y 63), hilo de review donde se decidió
