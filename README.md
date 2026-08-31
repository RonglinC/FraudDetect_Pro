# FraudDetect_Pro

Full-stack fraud detection platform. Walk an interview by opening these files in order.

## Resume bullets → code

1. **LLM-assisted analysis of transaction behavior / anomalous patterns**
   - `backend/app/llm_assistant.py` — system prompt, OpenAI client, local fallback
   - `POST /llm/analyze` — LLM layer on top of scores
   - Anonymous patterns = IsolationForest on PCA `V1–V28` in `backend/app/anomaly.py`

2. **REST APIs that score transactions for downstream consumers**
   - `POST /score` — risk score + allow / challenge / block
   - `POST /pipeline/ingest`, `POST /pipeline/transform`, `GET /anomalies/patterns`
   - Chatbot and Flask homepage consume these APIs

3. **Data ingestion + processing pipeline for inference**
   - `backend/app/pipeline.py` — SQLite logs → features → PCA → `V1–V28`
   - Startup fits the pipeline so live scoring uses the same vector

4. **Anomaly detection with behavioral analytics**
   - `backend/app/anomaly.py` — merchant/amount rules + IsolationForest
   - Examples: Starbucks > $500, Uber > $300, micro-txns, unknown merchants

5. **Dockerized inference that can scale**
   - `Dockerfile` — FastAPI inference image (`uvicorn --workers 2`)
   - `docker-compose.yml` — `inference-1` + `inference-2` behind nginx
   - `nginx/nginx.conf` — load balancer

## Run locally

```bash
make install
make run
# other terminal
BACKEND_URL=http://127.0.0.1:8000 PORT=5000 python frontend/frontend.py
```

```bash
docker compose up --build
```

Demo users: `alice` / `Passw0rd!`, `heidi` / `Heidi2025`.

Set `OPENAI_API_KEY` to send chatbot explanations through an LLM; otherwise the same prompt path uses the local fallback.
