FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY scripts ./scripts
COPY workflows ./workflows
COPY examples ./examples
COPY benchmarks ./benchmarks

ENV PYTHONPATH=backend
ENV CODE_AGENT_PROVIDER=offline

EXPOSE 8770
CMD ["python", "scripts/workflow_web.py", "--host", "0.0.0.0", "--port", "8770", "--store", ".homework2/runs.db"]
