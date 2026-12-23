// Запуск из папки moderation:
//   docker compose run --rm k6 run -e RATE=20 -e DURATION=1m /scripts/k6.js

import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE_URL || 'http://host.docker.internal:8000';
const RATE = Number(__ENV.RATE || 20);
const DURATION = __ENV.DURATION || '1m';
const ITEM_IDS = JSON.parse(open('/scripts/item_ids.json'));

export const options = {
  scenarios: {
    simple_predict: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: 50,
      maxVUs: 500,
    },
  },
  thresholds: {
    http_req_duration: ['p(99)<500'],
    http_req_failed: ['rate<0.005'],
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
};

export default function () {
  const itemId = ITEM_IDS[Math.floor(Math.random() * ITEM_IDS.length)];
  const response = http.post(
    `${BASE}/simple_predict`,
    JSON.stringify({ item_id: itemId }),
    {
      headers: { 'Content-Type': 'application/json' },
      tags: { name: 'POST /simple_predict' },
    },
  );
  check(response, { 'status is 200': (r) => r.status === 200 });
}
