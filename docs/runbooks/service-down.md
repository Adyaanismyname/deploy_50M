# Service down (ServiceDown)

Prometheus cannot scrape the app for a minute.

1. `docker compose ps` (or `kubectl get pods`): is the container running and healthy?
2. Read its logs. A start-up failure prints a Python error; a missing `API_KEYS` stops the server on purpose.
3. If the model files are missing or wrong, `/ready` stays 503: check the `weights/` mount.
4. If it is running but not answering, restart it and look at memory: each worker holds about 225 MB of model.
