# Bad release or bad model

A release is a commit to `main`: the release workflow builds an image, commits its tag to `deploy/k8s/overlays/local/kustomization.yaml`, and ArgoCD rolls it out as a canary (25%, 50%, 100%). The analysis in `deploy/k8s/base/analysis.yaml` fails the canary when its 5xx rate is above 5% or its first-token p95 is above 2 s, or when it has no data.

1. `kubectl get rollout distil` and `kubectl get analysisrun`: is a canary running, aborted (`Degraded`, message `RolloutAborted`) or already promoted?
2. Aborted: nothing is broken for users, the stable pods keep serving. Fix forward in a new commit, or revert the release commit so Git matches what runs.
3. Already promoted and users are affected: `git revert <the bump commit "Deploy sha-...">` and push to `main`. ArgoCD syncs the old tag and runs it as a canary, so traffic has to reach it for the analysis to pass. To skip the 3-minute poll, `kubectl -n argocd annotate app distil argocd.argoproj.io/refresh=hard --overwrite`.
4. Model quality, not performance: the model is pinned in `weights.env`; revert the PR that changed the pin, the eval gate runs on that PR too.
5. Check the rollback worked: `kubectl get rollout distil` shows `Healthy`, and first-token p95 and 5xx rate return to normal on the dashboard.

If a rollback stalls because the old image is gone from the cluster, the pods show `ImagePullBackOff`; the GHCR package must stay public and the tag must exist there.
