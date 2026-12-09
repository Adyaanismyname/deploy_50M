import http from "k6/http";
import { check } from "k6";

export const options = {
  stages: [
    { duration: "1m", target: 4 },
    { duration: "3m", target: 24 },
    { duration: "3m", target: 24 },
    { duration: "1m", target: 2 },
    { duration: "4m", target: 2 },
  ],
  noConnectionReuse: true,
  thresholds: { http_req_failed: ["rate<0.005"] },
};

const url = __ENV.URL || "http://distil:8000/v1/generate";
const params = { headers: { "X-API-Key": __ENV.API_KEY || "dev-key", "Content-Type": "application/json" } };

export default function () {
  const r = http.post(url, JSON.stringify({ prompt: "Explain what a kubernetes pod is.", max_new_tokens: 64 }), params);
  check(r, { ok: (x) => x.status === 200 });
}
