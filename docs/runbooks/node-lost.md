# A node (or the whole local cluster) is lost

Not tested on a real multi-node cluster: kind here has one node, so losing it loses the cluster.

Local kind cluster gone (Docker restart, machine reboot, `kind delete`):
1. Start Docker, then `kubectl get nodes`. If the node container survived it comes back Ready by itself.
2. If it did not: recreate it (`deploy/k8s/kind.yaml` with the absolute path of `./weights`), install `kube-prometheus-stack`, `keda`, `argo-rollouts` and `argo-cd` with Helm (see README Phase 6 and 7), create the `distil-keys` Secret, then `kubectl apply -f deploy/k8s/argocd/application.yaml`. ArgoCD recreates everything else from Git.
3. Keep load running while the first canary goes out, or the analysis fails for lack of data.

Several nodes (not built): pods on a lost node are marked unreachable after the default 5 minutes and rescheduled elsewhere; with `minReplicaCount: 1` that is 5 minutes of no service, so keep two replicas on different nodes (anti-affinity) for anything that matters. The PodDisruptionBudget does not apply to a node that just died.
