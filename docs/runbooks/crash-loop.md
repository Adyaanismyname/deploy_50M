# Crash loop (CrashLoop)

The app process started 3 or more times in 15 minutes.

1. Read the logs from just before each restart. Look for an out-of-memory kill (`docker inspect` shows `OOMKilled`) and lower `WORKERS`, each worker holds about 225 MB.
2. If the error is in start-up, it will repeat every time: fix the cause (config, weights) instead of restarting.
3. If it began after a release, redeploy the previous image tag.
