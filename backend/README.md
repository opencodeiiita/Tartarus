
# Tartarus Backend

The backend is built with FastAPI and uses Python 3.12.
Dependencies are managed with uv.

## Getting started

Make sure you have uv installed. From the repository root, run:

```sh
cd backend
uv sync --locked
cp .env.example .env
```

The `.env` file contains the local backend configuration.
You can change `APP_VERSION` or `FRONTEND_ORIGIN` if needed.
The frontend origin defaults to `http://localhost:5173`.

The storage layer talks to MongoDB. `MONGODB_URL` defaults to
`mongodb://localhost:27017` and `MONGODB_DATABASE` defaults to
`tartarus`. Start MongoDB before the backend, for example:

```sh
docker run -d --name tartarus-mongo -p 127.0.0.1:27017:27017 mongo:7
```

The application connects on startup, creates its indexes if they are
missing, and closes the connection on shutdown. If MongoDB is not
reachable the backend stops with a connection error instead of serving
requests with a broken database.

Keep `.env` out of Git and use `.env.example` as the template.

## Running the backend

From the `backend/` directory, run:

```sh
uv run uvicorn app.main:app --reload
```

The server will be available at http://localhost:8000.

To check if the backend is running, visit:

- http://localhost:8000/api/health — returns the status, version and current UTC time.
- http://localhost:8000/docs — interactive API documentation.

## Running checks

CI runs these on every pull request. From the `backend/` directory, run:

```sh
uv run ruff check .
uv run pytest
```

## Adding dependencies

Use `uv add <package>` when adding a new dependency so that
`pyproject.toml` and `uv.lock` stay in sync.
