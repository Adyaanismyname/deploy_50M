import http from "k6/http";
import { sleep } from "k6";

const prompts = {
  normal: [
    "What is the capital of France?",
    "Give me three tips for better sleep.",
    "Explain what a kubernetes pod is.",
    "Why is the sky blue?",
    "Write a short poem about the sea.",
    "What does a database index do?",
    "How do plants make food?",
    "Suggest a name for a coffee shop.",
    "What is the difference between a virus and a bacterium?",
    "How do I boil an egg?",
    "What are the planets in the solar system?",
    "Tell me a fun fact about octopuses.",
  ],
  shifted: [
    "Explain what this code does and find the bug:\n\ndef merge(a, b):\n    out = []\n    i = j = 0\n    while i < len(a) and j < len(b):\n        if a[i] <= b[j]:\n            out.append(a[i])\n            i += 1\n        else:\n            out.append(b[j])\n            j += 1\n    out.extend(a[i:])\n    return out\n\ndef sort(xs):\n    if len(xs) < 2:\n        return xs\n    mid = len(xs) // 2\n    return merge(sort(xs[:mid]), sort(xs[mid:]))\n\nprint(sort([5, 3, 8, 1, 9, 2]))",
    "Summarize the following text in two sentences. The city council met on Tuesday evening to discuss the new transport plan, which would add three bus lines, extend the tram to the airport and close the old bridge to cars on weekends. Supporters said the plan would cut traffic in the center by a fifth and make the air cleaner, while shop owners near the bridge worried that fewer cars would mean fewer customers. The council also heard from cyclists, who asked for protected lanes on the main roads, and from parents, who wanted safer crossings near schools. After three hours of debate the council agreed to run a six month trial of the weekend bridge closure and to publish traffic and sales figures every month before a final vote.",
    "Traduis en anglais et explique le sens : « Le petit prince s'assit sur une pierre et leva les yeux vers le ciel. Il se demandait si les étoiles étaient éclairées afin que chacun puisse un jour retrouver la sienne. Le renard lui avait dit que l'essentiel est invisible pour les yeux, et il commençait à comprendre ce que cela voulait dire. »",
    "یہ متن پڑھ کر بتائیں کہ اس کا مرکزی خیال کیا ہے: شہر میں بارش کے بعد سڑکیں پانی سے بھر گئیں اور لوگوں کو دفتر پہنچنے میں کئی گھنٹے لگ گئے۔ انتظامیہ نے کہا کہ نکاسی آب کا نظام پرانا ہے اور اسے بدلنے کے لیے نئے منصوبے پر کام جاری ہے۔ شہریوں کا کہنا ہے کہ یہ مسئلہ ہر سال ہوتا ہے اور اب فوری حل کی ضرورت ہے۔",
    "Here is a log from a failing service. What went wrong?\n\n2026-12-01T10:00:01Z INFO starting worker pool size=8\n2026-12-01T10:00:02Z INFO connected to database host=db-1\n2026-12-01T10:05:13Z WARN slow query took=2.4s table=orders\n2026-12-01T10:05:44Z WARN slow query took=5.9s table=orders\n2026-12-01T10:06:10Z ERROR connection pool exhausted waiting=32\n2026-12-01T10:06:11Z ERROR request failed status=503 path=/checkout\n2026-12-01T10:06:15Z ERROR request failed status=503 path=/checkout\n2026-12-01T10:07:00Z INFO autovacuum finished table=orders\n2026-12-01T10:07:02Z INFO pool recovered waiting=0",
  ],
};

const list = prompts[__ENV.MODE || "normal"];
const url = __ENV.URL || "http://localhost:8000/v1/generate";
const params = { headers: { "X-API-Key": __ENV.API_KEY || "dev-key", "Content-Type": "application/json" } };

export const options = { vus: 2, duration: __ENV.DURATION || "10m" };

export default function () {
  const prompt = list[Math.floor(Math.random() * list.length)];
  http.post(url, JSON.stringify({ prompt, max_new_tokens: 128, stream: false }), params);
  sleep(1);
}
