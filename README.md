# community

Microservicio de gestión de servidores, canales y miembros.

## Requisitos

- Python 3.12
- Docker (para levantar Postgres y RabbitMQ)

## Setup

```bash
python -m venv .venv
```

**Windows:**
```bash
.venv\Scripts\activate
```

**Linux / Mac:**
```bash
source .venv/bin/activate
```

```bash
pip install -r requirements.txt -r requirements-dev.txt
```

`requirements.txt` son las dependencias de runtime, las que van a la imagen de Docker.
`requirements-dev.txt` son las herramientas de lint y cobertura que usa el CI.

Copiá el archivo de variables de entorno:

```bash
cp .env.example .env
```

El `.env.example` tiene valores que funcionan con la infraestructura levantada por el `docker-compose.yml` de este repo. Si usás Postgres o RabbitMQ con otras credenciales, editá `DATABASE_URL` y `RABBITMQ_URL` en `.env`.

## Infraestructura local (Postgres + RabbitMQ)

El `docker-compose.yml` levanta la base de datos y RabbitMQ. No levanta la app — eso se hace con uvicorn para poder usar `--reload` durante el desarrollo.

```bash
docker compose up -d community-db rabbitmq
```

Esto deja corriendo:
- Postgres en `localhost:5432` (usuario `admin`, contraseña `password`, base `community_db`)
- RabbitMQ en `localhost:5672`, management UI en `http://localhost:15672` (usuario `guest`, contraseña `guest`)

Aplicá las migraciones sobre la base:

```bash
alembic upgrade head
```

## Levantar el servidor

```bash
uvicorn app.main:app --reload
```

Queda disponible en `http://localhost:8000`.  
Docs interactivas: `http://localhost:8000/docs`.

### Probar endpoints desde Swagger

Los endpoints requieren el header `X-User-Id` con un UUID que identifica al usuario. Cuando el tráfico llega a través del API Gateway, este header lo inyecta el gateway automáticamente a partir del JWT validado — no hace falta enviarlo manualmente.

Para pruebas directas contra Swagger (`http://localhost:8000/docs`) sin pasar por el gateway, agregá el header manualmente con cualquier UUID válido:

```
550e8400-e29b-41d4-a716-446655440000
```

En Swagger, agregalo en el campo `X-User-Id` antes de ejecutar cada request. Para endpoints con ícono opcional, dejá el campo sin tildar ("Send empty value" debe estar desmarcado).

## Eventos publicados al bus

Cada operación que modifica estado publica un evento al exchange `discordia.events` de RabbitMQ (routing key = `eventType`):

| Evento | Cuándo |
|---|---|
| `community.server.created` | Se crea un servidor |
| `community.member.joined` | Un usuario se une (al crear servidor o aceptar invitación) |
| `community.member.left` | Un usuario abandona un servidor |
| `community.channel.created` | Se crea un canal |
| `community.channel.updated` | Se edita un canal |
| `community.channel.deleted` | Se elimina un canal |
| `community.server.ownership-transfer-changed` | Se propone, se cancela o se rechaza una transferencia de propiedad, o se cancela sola porque el destinatario dejó el servidor (SCRUM-35) |
| `community.server.ownership-transferred` | El destinatario acepta la transferencia y pasa a ser el owner; va junto con `community.member.permissions-changed` de los dos (SCRUM-35) |
| `community.role.deleted` | Se elimina un rol, aunque nadie lo tuviera (SCRUM-64). Si alguien lo tenía, va además `community.member.permissions-changed` con sus permisos recalculados |
| `community.report.created` | Un miembro reporta un mensaje o un usuario (ADR-0020). No en el reintento del mismo envío. No lleva el motivo |
| `community.report.reviewed` | Un moderador marca como revisado un grupo de reportes, solo si cambió alguno |
| `community.server.roles-reordered` | Se reordena la jerarquía de roles y el orden cambió (SCRUM-65). No va con `community.member.permissions-changed`: el orden no cambia los permisos de nadie |
| `community.audit-entry.recorded` | Una acción de moderación queda en el registro de auditoría: expulsar, banear, revocar un baneo, silenciar, levantar un silencio o eliminar un rol. Una vez por entrada, solo si la acción se aplicó. Lleva `{ serverId, entryId, action }`, nunca el motivo del baneo |

El servicio no arranca si RabbitMQ no está disponible: `connect()` falla en el lifespan. El `restart: unless-stopped` del docker-compose recupera el contenedor cuando el broker levanta.

Para ver los eventos en tiempo real, creá una cola en `http://localhost:15672`, bindeala al exchange `discordia.events` con routing key `#` y usá Get Messages.

## Correr los tests

Los tests usan `community_test_db` y crean/eliminan las tablas solos — no hace falta correr migraciones para testear.

```bash
pytest tests/ -v
```

Para reproducir el gate del CI:

```bash
pytest tests/ --cov=app --cov-report=term-missing --cov-fail-under=70
```

Falla si la cobertura baja de 70%.

## Lint

El CI corre ruff en modo bloqueante. Antes de abrir un PR:

```bash
ruff check .
ruff format --check .
```

Para arreglar automáticamente:

```bash
ruff check --fix .
ruff format .
```

La config está en `ruff.toml`.

## CI

Cada push a una rama con PR abierto contra `develop` dispara el pipeline: lint, tests con
gate de cobertura ≥70%, build de la imagen Docker y escaneo de secretos sobre el historial
completo. El merge queda bloqueado si alguno falla.
