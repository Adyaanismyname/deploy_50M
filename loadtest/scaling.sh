#!/usr/bin/env bash
# usage: loadtest/scaling.sh exp1|exp2|exp3|exp4|exp5
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE=${IMAGE:-deploy-app:latest}
DURATION=${DURATION:-60s}
OUT=loadtest/results/$1
mkdir -p "$OUT"

now() { perl -MTime::HiRes=time -e 'printf "%.2f\n", time'; }

start() {
  local name=$1 port=$2 cpus=$3 image=$4
  shift 4
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" --cpus "$cpus" --memory "$((cpus * 512))m" -p "$port:8000" \
    -v "$PWD/weights:/models:ro" -e API_KEYS=dev-key -e RATE_LIMIT_PER_MIN=1000000 "$@" "$image" >/dev/null
}

ready() {
  for _ in $(seq 600); do curl -sf "localhost:$1/ready" >/dev/null && return; sleep 0.2; done
  echo "not ready after 2 min, see: docker logs" >&2
  exit 1
}

load() {
  echo "$1: $2 users"
  k6 run -q -e VUS="$2" -e DURATION="$DURATION" -e URLS="$3" --summary-export "$1" loadtest/fixed.js >/dev/null
}

stop() { docker rm -f "$@" >/dev/null; }

docker info --format '{{.NCPU}} CPUs, {{.MemTotal}} bytes' > "$OUT/machine.txt"

case $1 in
exp1)
  start s1 8001 2 "$IMAGE" -e WORKERS=2
  ready 8001
  for v in 1 3 10 50 100; do load "$OUT/vus$v.json" $v http://localhost:8001; done
  stop s1
  ;;
exp2)
  for mode in batching threads; do
    if [ $mode = batching ]; then start s1 8001 2 "$IMAGE" -e WORKERS=2
    else start s1 8001 2 "$IMAGE" -e BATCHING=0 -e MAX_CONCURRENT=2; fi
    ready 8001
    for v in 1 4 16 32; do load "$OUT/${mode}_vus$v.json" $v http://localhost:8001; done
    stop s1
  done
  ;;
exp3)
  for shape in 4x2 2x4 1x8; do
    n=${shape%x*} cpus=${shape#*x} urls=""
    for i in $(seq 1 "$n"); do
      start "s$i" $((8000 + i)) "$cpus" "$IMAGE" -e WORKERS="$cpus"
      urls="$urls,http://localhost:$((8000 + i))"
    done
    for i in $(seq 1 "$n"); do ready $((8000 + i)); done
    for v in 32 64; do load "$OUT/${shape}_vus$v.json" $v "${urls#,}"; done
    stop $(for i in $(seq 1 "$n"); do echo "s$i"; done)
  done
  ;;
exp4)
  key=$(kubectl get secret distil-keys -o jsonpath='{.data.API_KEYS}' | base64 -d | cut -d, -f1)
  t0=$(date +%s)
  (while sleep 5; do
    kubectl get pods -l app=distil -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.creationTimestamp} {.status.conditions[?(@.type=="Ready")].status} {.status.conditions[?(@.type=="Ready")].lastTransitionTime}{"\n"}{end}'
  done) > "$OUT/pods.txt" &
  watcher=$!
  kubectl run k6-ramp -i --rm --restart=Never --image=grafana/k6 --env "API_KEY=$key" -- run -q - < loadtest/ramp.js || true
  sleep 600
  kill $watcher; wait $watcher 2>/dev/null || true
  t1=$(date +%s)
  kubectl -n monitoring port-forward svc/kps-kube-prometheus-stack-prometheus 9090 >/dev/null &
  pf=$!
  sleep 3
  q() {
    curl -sG localhost:9090/api/v1/query_range --data-urlencode "query=$2" \
      --data-urlencode "start=$t0" --data-urlencode "end=$t1" --data-urlencode step=15 > "$OUT/$1.json"
  }
  q replicas 'count(generate_in_flight)'
  q load 'sum(generate_in_flight + generate_waiting)'
  q rps 'sum(rate(http_requests_total{path="/v1/generate",status="200"}[1m]))'
  q errors 'sum(rate(http_requests_total{path="/v1/generate",status=~"5.."}[1m])) or vector(0)'
  q ttft_p95 'histogram_quantile(0.95, sum by (le) (rate(generate_first_token_seconds_bucket[1m])))'
  kill $pf; wait $pf 2>/dev/null || true
  ;;
exp5)
  tmp=$(mktemp -d)
  cp weights/model_fp32.onnx weights/tokenizer.json weights/vocab.json weights/config.json "$tmp"
  printf 'FROM %s\nCOPY --chmod=755 model_fp32.onnx tokenizer.json vocab.json config.json /models/\n' "$IMAGE" | docker build -q -t deploy-app:baked -f - "$tmp" >/dev/null
  rm -r "$tmp"
  echo "variant,run,seconds" > "$OUT/cold_start.csv"
  for variant in mounted baked; do
    for run in 1 2 3 4 5; do
      t=$(now)
      if [ $variant = mounted ]; then start s1 8001 2 "$IMAGE" -e WORKERS=2
      else docker rm -f s1 >/dev/null 2>&1 || true
        docker run -d --name s1 --cpus 2 --memory 1024m -p 8001:8000 -e API_KEYS=dev-key -e WORKERS=2 deploy-app:baked >/dev/null; fi
      ready 8001
      echo "$variant,$run,$(echo "$(now) - $t" | bc)" | tee -a "$OUT/cold_start.csv"
      stop s1
    done
  done
  docker image inspect -f '{{.Size}}' "$IMAGE" deploy-app:baked > "$OUT/image_sizes.txt"
  ;;
esac
