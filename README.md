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
pip install -r requirements.txt
```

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

Los endpoints requieren el header `X-User-Id` con un UUID que identifica al usuario. Como el servicio de identidad es externo, podés usar cualquier UUID válido para pruebas locales:

```
550e8400-e29b-41d4-a716-446655440000
```

En Swagger, agregalo en el campo `X-User-Id` antes de ejecutar cada request. Para endpoints con ícono opcional, dejá el campo sin tildar ("Send empty value" debe estar desmarcado).

## Correr los tests

Los tests usan `community_test_db` y crean/eliminan las tablas solos — no hace falta correr migraciones para testear.

```bash
pytest tests/ -v
```
