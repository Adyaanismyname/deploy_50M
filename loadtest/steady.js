import http from "k6/http";

export const options = {
  vus: Number(__ENV.VUS || 1),
  duration: __ENV.DURATION || "40s",
  noConnectionReuse: true,
};

const url = __ENV.URL || "http://localhost:8001/v1/generate";
const params = { headers: { "X-API-Key": __ENV.API_KEY || "dev-key", "Content-Type": "application/json" } };
const body = JSON.stringify({ prompt: "Explain what a kubernetes pod is.", max_new_tokens: 64 });

export default function () {
  http.post(url, body, params);
}
