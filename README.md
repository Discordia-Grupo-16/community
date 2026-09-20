# community

Microservicio de gestión de servidores, canales y miembros.

## Requisitos

- Python 3.12
- PostgreSQL corriendo localmente en el puerto 5432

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

Copiá el archivo de variables de entorno y ajustá si es necesario:

```bash
cp .env.example .env
```

Por defecto usa usuario `postgres` con contraseña `postgres`. Si tu instalación local es distinta, editá `DATABASE_URL` en `.env`.

## Base de datos

**Con Postgres instalado localmente:**

```bash
psql -U postgres -c "CREATE DATABASE community_db;"
psql -U postgres -c "CREATE DATABASE community_test_db;"
```

**Con Docker:**

```bash
docker exec <nombre-del-contenedor> psql -U postgres -c "CREATE DATABASE community_db;"
docker exec <nombre-del-contenedor> psql -U postgres -c "CREATE DATABASE community_test_db;"
```

Aplicá las migraciones sobre la base principal:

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