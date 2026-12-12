import http from "k6/http";
import { sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const okDuration = new Trend("ok_duration", true);
const tokens = new Counter("tokens");
const urls = (__ENV.URLS || "http://localhost:8000").split(",");
const params = { headers: { "X-API-Key": __ENV.API_KEY || "dev-key", "Content-Type": "application/json" } };
const body = JSON.stringify({ prompt: "Explain what a kubernetes pod is.", max_new_tokens: 64, stream: false });

export const options = {
  vus: Number(__ENV.VUS || 1),
  duration: __ENV.DURATION || "60s",
  noConnectionReuse: true,
  summaryTrendStats: ["avg", "p(50)", "p(95)", "p(99)", "max"],
};

export default function () {
  const r = http.post(`${urls[__VU % urls.length]}/v1/generate`, body, params);
  if (r.status === 200) {
    okDuration.add(r.timings.duration);
    tokens.add(r.json("tokens"));
  } else {
    sleep(1);
  }
}
