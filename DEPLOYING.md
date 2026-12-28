# Deploy J.E.S.S.I.C.A. to Render without GitHub

Render does not deploy a local folder or ZIP directly. This path builds Docker
images on your computer, publishes them to Docker Hub, and deploys those images
from Render. You need Docker Desktop running, a Docker Hub account, and a
Render account.

The backend runs Ollama and downloads both configured Qwen models on first
startup. It needs a paid Render `2c-4g` instance and a 20 GB persistent disk;
CPU inference will be slower than local GPU inference.

## 1. Publish the backend image

Create two Docker Hub repositories named `jessica-backend` and
`jessica-frontend`. Public images are easiest to deploy, but anyone can
download them and inspect the bundled application code. If you want to keep
the code private, use private images and configure Docker Hub registry
credentials in Render before creating the services.

In PowerShell, from the project root:

```powershell
docker login
docker build -t YOUR_DOCKERHUB_NAME/jessica-backend:latest -f Dockerfile .
docker push YOUR_DOCKERHUB_NAME/jessica-backend:latest
```

In Render, create a **Web Service** using the existing image
`docker.io/YOUR_DOCKERHUB_NAME/jessica-backend:latest`. Select a paid `2 CPU /
4 GB` instance. Add a persistent disk mounted at `/var/data` with 20 GB.

Set these backend environment variables:

| Key | Value |
| --- | --- |
| `FAST_MODEL` | `qwen2.5:0.5b` |
| `SMART_MODEL` | `qwen2.5:1.5b` |
| `OLLAMA_MODELS` | `/var/data/ollama` |
| `HF_HOME` | `/var/data/hf-cache` |
| `JESSICA_DB_FILE` | `/var/data/jessica_memory.db` |
| `JESSICA_API_KEY` | Generate a long random secret; keep it private |

Set the health check path to `/api/status`. Render supplies the port
automatically. Wait for the backend's first deploy to finish downloading both
models, then copy its public HTTPS URL (for example,
`https://jessica-backend.onrender.com`).

If you use ElevenLabs, add `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, and
`ELEVENLABS_MODEL_ID` to the backend environment in Render. Never put these
values in the Docker image or repository.

## 2. Build and publish the frontend image

Replace the URL below with the actual backend URL from Render:

```powershell
docker build `
  --build-arg NEXT_PUBLIC_API_BASE=https://jessica-backend.onrender.com `
  --build-arg NEXT_PUBLIC_API_KEY_REQUIRED=true `
  -t YOUR_DOCKERHUB_NAME/jessica-frontend:latest `
  -f frontend/Dockerfile frontend
docker push YOUR_DOCKERHUB_NAME/jessica-frontend:latest
```

In Render, create another **Web Service** using
`docker.io/YOUR_DOCKERHUB_NAME/jessica-frontend:latest`. The Docker image
listens on port `10000`; the free instance is sufficient for a small demo.

Open the frontend's HTTPS URL. On the first protected API request, enter the
backend's `JESSICA_API_KEY`. The key is kept only for the current browser
session. The public `/api/status` health check does not require the key; other
backend routes do.

## Updates and cloud limitations

To update the app, rebuild and push the relevant image, then trigger a deploy
of that image in Render. Rebuild the frontend image if the backend URL changes;
the API URL is embedded at frontend build time.

The deployed backend runs on Render, not on a visitor's computer. It cannot
open local applications or use local offline speech processing. Browser
microphone and camera features depend on HTTPS permissions.

The project also includes a `render.yaml` Blueprint for Git-based deployments,
but the Docker Hub steps above do not require GitHub.
