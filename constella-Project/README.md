# Constella

Constella runs as two Docker services:

- `backend`: FastAPI on port `8000`
- `frontend`: Next.js on port `3000`

## Run With Docker

Start Colima if you are using Docker from the CLI:

```bash
colima start
docker context use colima
docker ps
```

From the project root:

```bash
cd "/Users/bayan/Desktop/grad constella/constella-Project"
```

Build the containers:

```bash
docker-compose build
```

Run the app:

```bash
docker-compose up
```

Open the frontend:

```text
http://localhost:3000
```

Open the backend API docs:

```text
http://localhost:8000/docs
```

## Run In Background

```bash
docker-compose up -d
```

View logs:

```bash
docker-compose logs -f
```

View one service:

```bash
docker-compose logs -f backend
docker-compose logs -f frontend
```

## Stop

If the app is running in the foreground, press:

```text
Ctrl + C
```

Then stop and remove the containers:

```bash
docker-compose down
```

Stop Colima when you are finished:

```bash
colima stop
```

Check that no containers are running:

```bash
docker ps
```

## Rebuild After Changes

```bash
docker-compose build --no-cache
docker-compose up
```

## Environment

The local Docker setup reads backend secrets from:

```text
back-end/.env
```

Required values include:

```env
DATABASE_URL=
JWT_SECRET=
JWT_REFRESH_SECRET=
FRONTEND_URL=http://localhost:3000
COOKIE_SECURE=false
GROQ_API_KEY=
```

For production, keep the database external, inject secrets through the deployment platform, and use:

```env
NEXT_PUBLIC_API_URL=https://api.your-domain.com
FRONTEND_URL=https://app.your-domain.com
COOKIE_SECURE=true
```
